# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from datetime import date

from odoo import api, fields, models
from odoo.fields import Domain

PURCHASE = ("in_invoice", "in_refund")
REFUND = ("out_refund", "in_refund")
OPPOSITE = {"arrivals": "dispatches", "dispatches": "arrivals"}
# The VAT numbers of Greece and Northern Ireland start with other letters
VAT_PREFIX = {"GR": "EL", "GB": "XI"}


def spread(amount, weights, currency):
    """The amount over the lines by weight, to the cent: the parts add up to the amount"""
    total = sum(weights)
    if not total:
        weights = [1] * len(weights)
        total = len(weights)
    parts, given, seen = [], 0, 0
    for weight in weights:
        seen += weight
        part = currency.round(amount * seen / total) - given
        parts.append(currency.round(part))
        given = currency.round(given + part)
    return parts


class AccountMove(models.Model):
    _inherit = "account.move"

    pan_intrastat_skip = fields.Boolean(
        string="Not in Intrastat",
        copy=False,
        help="The goods did not cross the border of the country of the company, as in a "
        "triangular sale where the vendor delivers to the customer.",
    )
    pan_intrastat_refund = fields.Selection(
        [
            ("return", "Goods Returned"),
            ("price", "Lower Price"),
            ("cancel", "Not Delivered"),
        ],
        string="Reason for Intrastat",
        copy=False,
        help="Goods Returned: goes on the declaration the other way, in the month of the "
        "credit note.\n"
        "Lower Price: takes the amount off the month of the invoice.\n"
        "Not Delivered: takes amount and weight off the month of the invoice.\n"
        "Empty: read from the receipts and deliveries of the order.",
    )
    pan_intrastat_abroad = fields.Boolean(compute="_compute_pan_intrastat_abroad")

    @api.depends("src_dest_country_id", "partner_id", "partner_shipping_id")
    def _compute_pan_intrastat_abroad(self):
        for move in self:
            move.pan_intrastat_abroad = bool(move._pan_intrastat_country())

    @api.model
    def _pan_intrastat_countries(self):
        """The EU and Northern Ireland, that Odoo has as a country and inside the United
        Kingdom"""
        extra = self.env["res.country"].search([("code", "in", ("XI", "GB"))])
        return self.env.ref("base.europe").country_ids | extra

    def _pan_intrastat_country(self):
        """The country the goods come from or go to, if Intrastat asks for it"""
        self.ensure_one()
        country = self.src_dest_country_id
        if country == self.company_id.country_id:
            return country.browse()
        if country.code == "GB":
            partner = self.partner_shipping_id or self.partner_id
            vat = partner.commercial_partner_id.vat or ""
            postcode = partner.zip or ""
            if not (vat.upper()[:2] == "XI" or postcode.strip().upper()[:2] == "BT"):
                return country.browse()
        union = country in self.env.ref("base.europe").country_ids
        return country if union or country.code in ("XI", "GB") else country.browse()

    def _pan_intrastat_vat(self):
        """The VAT number of who gets the goods, in the country they go to. In a triangular
        sale the customer on the invoice has one of another country, and that is wrong."""
        self.ensure_one()
        code = self._pan_intrastat_country().code
        prefix = VAT_PREFIX.get(code, code)
        for partner in (self.partner_shipping_id, self.partner_id):
            vat = partner.commercial_partner_id.vat or ""
            if prefix and vat.upper().startswith(prefix):
                return vat.upper().replace(" ", "").replace(".", "")
        return False

    def _pan_intrastat_private(self):
        """Sold to somebody without a VAT number who is not a company"""
        self.ensure_one()
        if self.move_type in PURCHASE or self.fiscal_position_id.intrastat == "b2b":
            return False
        partner = self.commercial_partner_id
        return self.fiscal_position_id.intrastat == "b2c" or (
            not partner.is_company and partner.vat in (False, "", "/")
        )

    @api.model
    def _pan_intrastat_domain(self, companies, date_from, date_to):
        """All invoices that can have goods of this period. A lower price belongs to the
        month of the invoice it corrects, so the date of that one counts too."""

        def within(name):
            return Domain(name, ">=", date_from) & Domain(name, "<=", date_to)

        corrected = Domain("move_type", "in", REFUND) & within("reversed_entry_id.date")
        return (
            Domain("company_id", "in", companies.ids)
            & Domain("state", "=", "posted")
            & Domain(
                "move_type",
                "in",
                ("out_invoice", "in_invoice", "out_refund", "in_refund"),
            )
            & Domain("src_dest_country_id", "in", self._pan_intrastat_countries().ids)
            & Domain("pan_intrastat_skip", "=", False)
            & (within("date") | corrected)
        )

    def _pan_intrastat_lines(self):
        """{line of goods: what Intrastat needs of it}, the whole invoice looked at once:
        a discount and the delivery costs belong to all the goods on it.

        flow, month: the declaration it is for
        value: without delivery costs, in the currency of the company
        freight: its part of the delivery costs that are on the invoice
        factor: what to do with weight and quantity; a lower price has none
        """
        self.ensure_one()
        if self.pan_intrastat_skip or not self._pan_intrastat_country():
            return {}
        refund = self.move_type in REFUND
        purchase = self.move_type in PURCHASE
        sign = 1 if self.move_type in ("in_invoice", "out_refund") else -1
        own_flow = "arrivals" if purchase else "dispatches"
        goods, services, freight, discount = {}, 0, 0, 0
        for line in self.invoice_line_ids.filtered(
            lambda item: item.display_type == "product"
        ):
            amount = sign * line.balance
            if line.product_id.intrastat_type == "product":
                goods[line] = amount
            elif line._pan_intrastat_freight():
                freight += amount
            elif amount >= 0:
                services += amount
            elif not line._pan_intrastat_downpayment():
                discount += amount
        if not goods:
            return {}
        currency = self.company_id.currency_id
        values = list(goods.values())
        total = sum(values)
        everything = total + services + freight
        share = discount * total / everything if everything else discount
        discounts = spread(currency.round(share), values, currency)
        freights = spread(freight, values, currency)
        origin = self.reversed_entry_id
        month = self.date.replace(day=1)
        result = {}
        for line, value, less, costs in zip(
            goods, values, discounts, freights, strict=True
        ):
            if not line._pan_intrastat_crossed():
                continue
            kind = refund and (line._pan_intrastat_refund_kind() or "return")
            correction = kind in ("price", "cancel")
            way = -1 if correction else 1
            result[line] = {
                "flow": OPPOSITE[own_flow] if kind == "return" else own_flow,
                "month": origin.date.replace(day=1) if correction and origin else month,
                "value": way * currency.round(value + less),
                "freight": way * costs,
                "factor": {"price": 0, "cancel": -1}.get(kind, 1),
            }
        return result

    @api.model
    def _pan_intrastat_collect(self, companies, date_from, date_to):
        """(line, its Intrastat data) of all goods that belong to these months"""
        # Only what has goods: the others would each be read for nothing. A product that
        # the user may not see is still on the invoice.
        goods = Domain("product_tmpl_id", "any!", [("intrastat_type", "=", "product")])
        moves = self.search(
            self._pan_intrastat_domain(companies, date_from, date_to)
            & Domain("invoice_line_ids", "any!", Domain("product_id", "any!", goods))
        )
        return [
            (line, data)
            for move in moves
            for line, data in move._pan_intrastat_lines().items()
            if date_from <= data["month"] <= date_to
        ]

    @api.model
    def _pan_intrastat_values(self, companies, flow, date_from, date_to):
        """{month: {id of the invoice: value}}"""
        values = {}
        for line, data in self._pan_intrastat_collect(companies, date_from, date_to):
            if data["flow"] == flow:
                month = values.setdefault(data["month"], {})
                value = month.get(line.move_id.id, 0) + data["value"]
                if companies[:1].intrastat_accessory_costs:
                    value += data["freight"]
                month[line.move_id.id] = round(value, 2)
        return values


class AccountMoveLine(models.Model):
    _inherit = "account.move.line"

    def _pan_intrastat_freight(self):
        self.ensure_one()
        delivery = "is_delivery" in self.env["sale.order.line"]._fields and any(
            self.sudo().sale_line_ids.mapped("is_delivery")
        )
        return bool(self.product_id.is_accessory_cost or delivery)

    def _pan_intrastat_downpayment(self):
        self.ensure_one()
        return self.is_downpayment or any(
            self.sudo().sale_line_ids.mapped("is_downpayment")
        )

    def _pan_intrastat_moves(self):
        """The receipts and deliveries of the order of this line"""
        self.ensure_one()
        line = self.sudo()
        moves = line.sale_line_ids.move_ids | line.purchase_line_id.move_ids
        return moves.filtered(lambda move: move.state != "cancel")

    def _pan_intrastat_crossed(self):
        """Not from vendor to customer, nor in or out of a warehouse in another country"""
        moves = self._pan_intrastat_moves()
        if not moves:
            return True
        home = self.company_id.country_id
        for move in moves:
            abroad = move.picking_type_id.warehouse_id.partner_id.country_id
            through = move._is_dropshipped() or move._is_dropshipped_returned()
            if not through and (not abroad or abroad == home):
                return True
        return False

    def _pan_intrastat_refund_kind(self):
        """What a credit note is for: as filled in, else as the order shows. False: nobody
        can tell, there is no order with a receipt or delivery."""
        self.ensure_one()
        if self.move_id.pan_intrastat_refund:
            return self.move_id.pan_intrastat_refund
        moves = self._pan_intrastat_moves().filtered(lambda move: move.state == "done")
        if not moves:
            return False
        purchase = self.move_id.move_type in PURCHASE
        if purchase:
            back = moves.filtered(lambda m: m.location_dest_id.usage == "supplier")
            orders = self.sudo().purchase_line_id
            moved = sum(orders.mapped("qty_received"))
        else:
            back = moves.filtered(lambda m: m.location_id.usage == "customer")
            orders = self.sudo().sale_line_ids
            moved = sum(orders.mapped("qty_delivered"))
        if back:
            return "return"
        # Still as much invoiced as was moved: the invoice was for too much, or made again
        invoiced = sum(orders.mapped("qty_invoiced"))
        return "cancel" if invoiced >= moved else "price"


def month_end(day):
    return fields.Date.end_of(day, "month")


def month_start(year, month):
    return date(int(year), int(month), 1)
