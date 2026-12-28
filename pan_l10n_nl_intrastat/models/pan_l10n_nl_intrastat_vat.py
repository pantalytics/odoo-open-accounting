# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from collections import defaultdict

from odoo import Command, fields, models
from odoo.exceptions import UserError

from odoo.addons.pan_accounting_intrastat.models.account_move import REFUND

# Of 3b only the goods; Odoo splits it, see pan_l10n_nl_books. 4b has goods and services.
BOXES = {
    "dispatches": ("3bg (omzet)", "3bt (omzet)"),
    "arrivals": ("4b (omzet)",),
}
TRIANGULAR = "3bt (omzet)"


class PanL10nNlIntrastatVat(models.TransientModel):
    """3b (goods) or 4b of the VAT return next to Intrastat. The tax office and the CBS
    compare them too, and they differ for good reasons: this names the reason."""

    _name = "pan.l10n.nl.intrastat.vat"
    _description = "Intrastat and VAT Return"

    declaration_ids = fields.Many2many("intrastat.product.declaration")
    declaration_type = fields.Selection(
        [("arrivals", "Arrivals"), ("dispatches", "Dispatches")], string="Type"
    )
    currency_id = fields.Many2one("res.currency")
    amount_vat = fields.Monetary(string="VAT Return")
    amount_intrastat = fields.Monetary(string="Intrastat")
    amount_difference = fields.Monetary(string="Difference")
    line_ids = fields.One2many("pan.l10n.nl.intrastat.vat.line", "comparison_id")

    def _compute_display_name(self):
        for record in self:
            record.display_name = self.env._("Intrastat and VAT Return")

    def _pan_compare(self):
        self.ensure_one()
        declarations = self.declaration_ids
        if (
            len(declarations.company_id) != 1
            or len(set(declarations.mapped("declaration_type"))) != 1
        ):
            raise UserError(
                self.env._("Choose declarations of one company and one type.")
            )
        if len(set(declarations.mapped("year_month"))) != len(declarations):
            raise UserError(self.env._("Choose one declaration per month."))
        company = declarations.company_id
        companies = company._pan_intrastat_companies()
        declarations = declarations._pan_with_companies(companies)
        flow = declarations[0].declaration_type
        vat = self._pan_vat(declarations, companies, flow)
        intrastat, by_hand = defaultdict(float), 0
        for line in declarations.computation_line_ids:
            value = line.amount_company_currency
            value += line.amount_accessory_cost_company_currency
            if line.invoice_line_id:
                intrastat[line.invoice_line_id] += value
            else:
                by_hand += value
        rows = defaultdict(lambda: [0, 0])
        for item in {**vat, **intrastat}:
            left, right = vat.get(item, 0), intrastat.get(item, 0)
            if company.currency_id.compare_amounts(left, right):
                row = rows[item.move_id, self._pan_reason(item, left, right)]
                row[0] += left
                row[1] += right
        if by_hand:
            rows[self.env["account.move"], "manual"] = [0, by_hand]
        amount_vat, amount_intrastat = (
            sum(vat.values()),
            sum(intrastat.values()) + by_hand,
        )
        self.write(
            {
                "declaration_type": flow,
                "currency_id": company.currency_id.id,
                "amount_vat": amount_vat,
                "amount_intrastat": amount_intrastat,
                "amount_difference": amount_vat - amount_intrastat,
                "line_ids": [
                    Command.clear(),
                    *(
                        Command.create(
                            {
                                "move_id": move.id,
                                "reason": reason,
                                "amount_vat": left,
                                "amount_intrastat": right,
                                "amount_difference": left - right,
                            }
                        )
                        for (move, reason), (left, right) in rows.items()
                        if company.currency_id.compare_amounts(left, right)
                    ),
                ],
            }
        )

    def _pan_vat(self, declarations, companies, flow):
        """{journal item: amount in the box}"""
        tags = declarations.env["account.account.tag"].search(
            [
                ("applicability", "=", "taxes"),
                ("country_id", "=", self.env.ref("base.nl").id),
            ]
        )
        # The names are not translated, but the field is
        boxes = tags.with_context(lang="en_US").filtered(
            lambda tag: tag.name.lstrip("+-") in BOXES[flow]
        )
        sign = 1 if flow == "arrivals" else -1
        amounts = {}
        for declaration in declarations:
            first, last = declaration._pan_period()
            for item in declarations.env["account.move.line"].search(
                [
                    ("company_id", "in", companies.ids),
                    ("parent_state", "=", "posted"),
                    ("date", ">=", first),
                    ("date", "<=", last),
                    ("tax_tag_ids", "in", boxes.ids),
                ]
            ):
                amounts[item] = sign * item.balance
        return amounts

    def _pan_reason(self, item, vat, intrastat):
        move, product = item.move_id, item.product_id
        if not move.is_invoice(include_receipts=True):
            return "entry"
        if vat and intrastat:
            return "costs"
        goods = product.intrastat_type == "product"
        tags = item.tax_tag_ids.with_context(lang="en_US").mapped("name")
        if intrastat:
            data = move._pan_intrastat_lines().get(item, {})
            if move.move_type in REFUND and data.get("factor") == 1:
                return "return"
            if data and data["month"] != move.date.replace(day=1):
                return "month"
            return "tax"
        if any(name.lstrip("+-") == TRIANGULAR for name in tags):
            return "triangular"
        if not product:
            return "product"
        if not goods:
            if item._pan_intrastat_freight() or vat * self._pan_way(move) < 0:
                return "costs"
            return "service"
        if move.pan_intrastat_skip or not item._pan_intrastat_crossed():
            return "triangular"
        if not move._pan_intrastat_country():
            return "country"
        data = move._pan_intrastat_lines().get(item, {})
        if move.move_type in REFUND:
            return "return" if data.get("factor") == 1 else "month"
        return "missing"

    def _pan_way(self, move):
        return -1 if move.move_type in REFUND else 1


class PanL10nNlIntrastatVatLine(models.TransientModel):
    _name = "pan.l10n.nl.intrastat.vat.line"
    _description = "Intrastat and VAT Return Difference"
    _order = "reason, id"

    comparison_id = fields.Many2one(
        "pan.l10n.nl.intrastat.vat", required=True, ondelete="cascade"
    )
    currency_id = fields.Many2one(related="comparison_id.currency_id")
    move_id = fields.Many2one("account.move", string="Invoice")
    partner_id = fields.Many2one(related="move_id.partner_id")
    reason = fields.Selection(
        [
            ("missing", "Not in Intrastat"),
            ("product", "Line without a product"),
            ("tax", "Not in This Box of the VAT Return"),
            ("country", "Goods Did Not Cross the Border"),
            ("entry", "Journal Entry"),
            ("triangular", "Triangular Sale"),
            ("service", "Service"),
            ("costs", "Delivery Costs or Discount"),
            ("return", "Goods Returned"),
            ("month", "Other Month"),
            ("manual", "Added by Hand"),
        ]
    )
    amount_vat = fields.Monetary(string="VAT Return")
    amount_intrastat = fields.Monetary(string="Intrastat")
    amount_difference = fields.Monetary(string="Difference")

    def action_open(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "res_model": "account.move",
            "res_id": self.move_id.id,
            "views": [(False, "form")],
        }
