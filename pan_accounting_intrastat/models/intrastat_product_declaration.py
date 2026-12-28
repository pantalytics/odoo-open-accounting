# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from collections import defaultdict

from dateutil.relativedelta import relativedelta

from odoo import Command, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import formatLang

from .account_move import REFUND, month_end, month_start

# What still changes on a declaration that is confirmed or done
AFTER_DRAFT = {
    "state",
    "note",
    "xml_attachment_id",
    "pan_filed",
    "pan_date_done",
    "declaration_line_ids",
}


class IntrastatProductDeclaration(models.Model):
    _inherit = "intrastat.product.declaration"

    company_id = fields.Many2one(
        default=lambda self: self.env.company._pan_intrastat_company()
    )
    # Nobody chooses it here, so "Replace -> Nihil" in the log says nothing
    action = fields.Selection(tracking=False)
    pan_check_ids = fields.One2many(
        "pan.intrastat.check", "declaration_id", string="To Check", readonly=True
    )
    pan_check_count = fields.Integer(compute="_compute_pan_check_count")
    pan_date_update = fields.Datetime(string="Updated On", readonly=True, copy=False)
    pan_date_done = fields.Datetime(string="Done On", readonly=True, copy=False)
    # {id of the invoice: value} as declared, to see what changed after that
    pan_filed = fields.Json(copy=False)
    pan_is_last = fields.Boolean(compute="_compute_pan_changed")
    pan_changed = fields.Boolean(compute="_compute_pan_changed")
    pan_change = fields.Monetary(
        string="Difference",
        compute="_compute_pan_changed",
        help="What the invoices of this month come to now, less what was declared.",
    )

    # --- The OCA selection follows the company one works in: a declaration of a company
    # that is exempt now would have no type any more.
    @api.model
    def _get_declaration_type(self):
        return [
            ("arrivals", self.env._("Arrivals")),
            ("dispatches", self.env._("Dispatches")),
        ]

    @api.depends("declaration_type", "year_month", "revision")
    def _compute_display_name(self):
        labels = dict(self._get_declaration_type())
        for declaration in self:
            name = f"{labels.get(declaration.declaration_type, '')} {declaration.year_month or ''}"
            if declaration.revision > 1:
                name = self.env._(
                    "%(name)s, correction %(number)s",
                    name=name,
                    number=declaration.revision - 1,
                )
            declaration.display_name = name.strip()

    @api.depends("pan_check_ids")
    def _compute_pan_check_count(self):
        for declaration in self:
            declaration.pan_check_count = len(declaration.pan_check_ids)

    def _pan_period(self):
        first = month_start(self.year, self.month)
        return first, month_end(first)

    @api.depends("state", "revision")
    def _compute_pan_changed(self):
        for decl in self:
            decl.pan_is_last = decl == decl._pan_last()
            decl.pan_changed, decl.pan_change = False, 0
            if decl.state == "done" and decl.pan_is_last and decl.pan_date_done:
                now, filed = decl._pan_values_now(), decl.pan_filed or {}
                decl.pan_changed = now != filed
                decl.pan_change = sum(now.values()) - sum(filed.values())

    def _pan_last(self):
        self.ensure_one()
        return self.search(
            [
                ("company_id", "=", self.company_id.id),
                ("declaration_type", "=", self.declaration_type),
                ("year_month", "=", self.year_month),
            ],
            order="revision desc",
            limit=1,
        )

    def _pan_values_now(self):
        first, last = self._pan_period()
        companies = self.company_id._pan_intrastat_companies()
        # Only to compare: who may see the declaration sees one amount of it
        values = (
            self.env["account.move"]
            .sudo()
            ._pan_intrastat_values(companies, self.declaration_type, first, last)
        )
        return {str(move): value for move, value in values.get(first, {}).items()}

    # --- What may change, and when --------------------------------------------------

    def _pan_check_draft(self):
        for declaration in self:
            if declaration.state != "draft":
                raise UserError(
                    self.env._(
                        "%s is not a draft. Set it back to draft, or make a correction.",
                        declaration.display_name,
                    )
                )

    def write(self, vals):
        fixed = {
            name for name in vals if not name.startswith(("message_", "activity_"))
        }
        if fixed - AFTER_DRAFT:
            self._pan_check_draft()
        return super().write(vals)

    def back2draft(self):
        """Not one that has a later correction: that one replaced it"""
        for declaration in self:
            if declaration != declaration._pan_last():
                raise UserError(
                    self.env._("There is a later correction of this declaration.")
                )
        self = self.with_context(pan_back_to_draft=True)
        result = super().back2draft()
        self.write({"pan_filed": False, "pan_date_done": False})
        return result

    def action_pan_correct(self):
        """The whole month again, as the next revision"""
        self.ensure_one()
        if self.state != "done" or self != self._pan_last():
            raise UserError(
                self.env._("Only the last declaration of a month is corrected.")
            )
        correction = self.copy()
        for line in self.computation_line_ids.filtered("pan_manual"):
            line.copy({"parent_id": correction.id, "declaration_line_id": False})
        correction.action_gather()
        return {
            "type": "ir.actions.act_window",
            "res_model": self._name,
            "res_id": correction.id,
            "views": [(False, "form")],
        }

    # --- The lines, from the invoices --------------------------------------------------

    @api.model
    def _pan_with_companies(self, companies):
        """With all branches: without the rights on one its goods would be left out"""
        missing = companies - self.env.user.company_ids
        if missing and not self.env.su:
            raise UserError(
                self.env._(
                    "This declaration is also for %s, and you have no access to it.",
                    ", ".join(missing.sudo().mapped("name")),
                )
            )
        allowed = self.env.companies | companies
        return self.with_context(allowed_company_ids=allowed.ids)

    def action_gather(self):
        self.ensure_one()
        self._pan_check_draft()
        companies = self.company_id._pan_intrastat_companies()
        decl = self._pan_with_companies(companies).with_context(pan_keep_manual=True)
        note = decl.note
        super(IntrastatProductDeclaration, decl).action_gather()
        decl.invalidate_recordset(["computation_line_ids"])
        decl.write(
            {
                "note": note,
                "action": "replace" if decl.computation_line_ids else "nihil",
                "pan_date_update": fields.Datetime.now(),
            }
        )
        decl._pan_check()
        return True

    def _prepare_html_note(self, notedict, key2label):
        """The check list has these, with a link"""
        return ""

    def _prepare_invoice_domain(self):
        """By where the goods go. The OCA goes by a setting on the fiscal position, which
        is off everywhere, and leaves out what was sold with VAT to a consumer."""
        companies = self.company_id._pan_intrastat_companies()
        return self.env["account.move"]._pan_intrastat_domain(
            companies, *self._pan_period()
        )

    def _get_intrastat_transaction(self, inv_line, notedict):
        """The one on the invoice, else [EU] 2020/1197 annex I part C table 1: 21 returned,
        12 sold to a consumer, 11 bought or sold.
        https://eur-lex.europa.eu/eli/reg_impl/2020/1197/oj"""
        move = inv_line.move_id
        own = move.intrastat_transaction_id
        code = "11"
        if move.move_type in REFUND:
            # Odoo copies the one of the invoice
            if own == move.reversed_entry_id.intrastat_transaction_id:
                kind = inv_line._pan_intrastat_refund_kind() or "return"
                if kind == "return":
                    own, code = own.browse(), "21"
        if own:
            return own
        if code == "11" and move._pan_intrastat_private():
            code = "12"
        return self.env.ref(f"intrastat_product.intrastat_transaction_{code}")

    def _get_region(self, inv_line, notedict):
        """The OCA reads orders and warehouses, that a bookkeeper may have no access to"""
        regions = self.env["intrastat.region"].sudo()
        if not regions.search_count(
            [("country_id", "=", self.company_id.country_id.id)], limit=1
        ):
            return regions.browse()
        return super(IntrastatProductDeclaration, self.sudo())._get_region(
            inv_line.sudo(), notedict
        )

    def _get_weight_and_supplunits(self, inv_line, hs_code, notedict):
        """The OCA has an error in the message for a unit that cannot be converted, and
        stops there. The check list asks for the quantity."""
        unit, uom = hs_code.intrastat_unit_id.uom_id, inv_line.product_uom_id
        if unit and uom and not uom._has_common_reference(unit):
            return 0.0, 0.0
        return super()._get_weight_and_supplunits(inv_line, hs_code, notedict)

    def _get_partner_and_warn_vat(self, inv_line, notedict):
        """The same error in its message for a VAT number that starts with GB"""
        move = inv_line.move_id
        return (move.partner_shipping_id or move.partner_id).commercial_partner_id

    def _get_transport(self, inv_line, notedict):
        """The OCA stops everything when the company has none; here it is a check"""
        move = inv_line.move_id
        return move.intrastat_transport_id or self.company_id.intrastat_transport_id

    def _update_computation_line_vals(self, inv_line, line_vals, notedict):
        move = inv_line.move_id
        line_vals["incoterm_id"] = move.invoice_incoterm_id.id
        # Given here, or the line reads that of the partner, whatever its country is
        line_vals["vat"] = (
            self.declaration_type == "dispatches" and move._pan_intrastat_vat()
        )
        return super()._update_computation_line_vals(inv_line, line_vals, notedict)

    def _handle_invoice_accessory_cost(self, invoice, lines_current_invoice, *totals):
        """The amounts of the lines, and only the lines that are for this declaration. The
        OCA counts every credit note as another delivery, and loses a cent of the costs."""
        first, _last = self._pan_period()
        # The OCA switches off reading ahead: one query for each field of each line
        invoice = invoice.with_context(prefetch_fields=True)
        amounts = {
            line.id: data for line, data in invoice._pan_intrastat_lines().items()
        }
        lines = []
        for vals in lines_current_invoice:
            data = amounts.get(vals["invoice_line_id"])
            if not data or (data["flow"], data["month"]) != (
                self.declaration_type,
                first,
            ):
                continue
            vals["amount_company_currency"] = data["value"]
            vals["amount_accessory_cost_company_currency"] = (
                data["freight"] if self.company_id.intrastat_accessory_costs else 0
            )
            vals["pan_statistical_value"] = data["value"] + data["freight"]
            vals["weight"] *= data["factor"]
            vals["suppl_unit_qty"] *= data["factor"]
            lines.append(vals)
        lines_current_invoice[:] = lines

    # --- What is missing ---------------------------------------------------------------

    def _pan_origin_required(self):
        """[EU] 2019/2152 asks the country of origin for dispatches; for arrivals the
        member states choose"""
        return self.declaration_type == "dispatches"

    def _pan_correction_from(self):
        """Below this a member state does not want to hear of a change"""
        return 0

    def _pan_check(self):
        self.ensure_one()
        self.pan_check_ids.unlink()
        rows = defaultdict(lambda: self.env["account.move"])
        for blocking, message, record, move in self._pan_problems():
            rows[blocking, message, f"{record._name},{record.id}"] |= move
        self.env["pan.intrastat.check"].create(
            [
                {
                    "declaration_id": self.id,
                    "sequence": number,
                    "blocking": blocking,
                    "message": message,
                    "record": record,
                    "move_ids": [Command.set(moves.ids)],
                }
                for number, ((blocking, message, record), moves) in enumerate(
                    rows.items()
                )
            ]
        )

    def _pan_problems(self):
        """(required, message, where, invoice)"""
        yield from self._pan_problems_of_invoices()
        yield from self._pan_problems_of_lines()
        yield from self._pan_problems_of_groups()
        yield from self._pan_problems_of_other_months()

    def _pan_problems_of_invoices(self):
        _ = self.env._
        companies = self.company_id._pan_intrastat_companies()
        Move = self.env["account.move"]
        gathered = self.computation_line_ids.invoice_line_id
        period = self._pan_period()
        for line, data in Move._pan_intrastat_collect(companies, *period):
            if data["flow"] != self.declaration_type:
                continue
            move, product = line.move_id, line.product_id
            if not product.get_hs_code_recursively() and line not in gathered:
                yield True, _("No commodity code"), product, move
            elif not data["value"] and data["factor"] and line.quantity:
                yield False, _("Free goods: add them with their value"), move, move
            elif line not in gathered and line.quantity:
                yield False, _("Not in the transactions"), move, move
        # The flow of a credit note depends on the answer, so both declarations ask
        for move in Move.search(Move._pan_intrastat_domain(companies, *period)):
            if not move._pan_intrastat_country():
                continue
            lines = move.invoice_line_ids.filtered(
                lambda item: item.display_type == "product"
            )
            goods = lines.filtered(
                lambda item: item.product_id.intrastat_type == "product"
            )
            if move.move_type in REFUND and any(
                not line._pan_intrastat_refund_kind() for line in goods
            ):
                message = _("Credit note: were the goods returned, or is it the price?")
                yield False, message, move, move
            own = (move.move_type in ("in_invoice", "in_refund")) == (
                self.declaration_type == "arrivals"
            )
            if own and lines.filtered(lambda item: not item.product_id):
                yield False, _("Line without a product: are these goods?"), move, move

    def _pan_problems_of_lines(self):
        _ = self.env._
        regions = self.env["intrastat.region"].search_count(
            [("country_id", "=", self.company_id.country_id.id)], limit=1
        )
        for line in self.computation_line_ids:
            move, code = line.invoice_id, line.hs_code_id
            where = line.product_id or move or self
            if not code:
                yield True, _("No commodity code"), where, move
            elif not (len(code.local_code) == 8 and code.local_code.isdecimal()):
                yield True, _("Commodity code is not 8 digits"), code, move
            moved = (
                line.weight or line.suppl_unit_qty or line.amount_company_currency > 0
            )
            if code.intrastat_unit_id and not line.suppl_unit_qty and moved:
                message = _(
                    "No quantity in %s: is it linked to a unit of measure?",
                    code.intrastat_unit_id.name,
                )
                yield True, message, where, move
            elif not code.intrastat_unit_id and not line.weight and moved:
                yield True, _("No weight"), where, move
            if not line.product_origin_country_code:
                required = self._pan_origin_required()
                yield required, _("No country of origin"), where, move
            if not line.src_dest_country_code:
                yield True, _("No country"), where, move
            if not line.transaction_id:
                yield True, _("No nature of transaction"), where, move
            if self.reporting_level == "extended" and not line.transport_id:
                message = _("No transport mode, also not in the settings")
                yield True, message, move or self, move
            if regions and not line.region_code:
                message = _("No region, also not in the settings")
                yield True, message, move or self, move
            if self.declaration_type == "dispatches":
                yield from self._pan_problems_of_vat(line)

    def _pan_problems_of_vat(self, line):
        _ = self.env._
        move = line.invoice_id
        partner = (move.partner_shipping_id or move.partner_id).commercial_partner_id
        partner = partner or line.partner_id
        if line.vat and partner:
            country = line.src_dest_country_id or partner.country_id
            Partner = self.env["res.partner"]
            vat, _code = Partner._run_vat_checks(
                country, line.vat, validation="setnull"
            )
            if not vat:
                yield False, _("VAT number is not valid"), partner, move
        elif not line.vat and move.move_type == "in_refund":
            message = _("No VAT number of the vendor")
            yield False, message, partner, move
        elif not line.vat and not (move and move._pan_intrastat_private()):
            message = _("No VAT number in %s", line.src_dest_country_code or "")
            yield False, message, partner or self, move

    def _pan_problems_of_groups(self):
        """A lower price goes with the goods it is for, and cannot be more than those"""
        groups = defaultdict(lambda: self.env["intrastat.product.computation.line"])
        for line in self.computation_line_ids:
            groups[line.group_line_hashcode()] |= line
        for lines in groups.values():
            amount = sum(lines.mapped("amount_company_currency"))
            amount += sum(lines.mapped("amount_accessory_cost_company_currency"))
            if amount < 0 or sum(lines.mapped("weight")) < 0:
                less = lines.filtered(lambda line: line.amount_company_currency < 0)
                move = less[:1].invoice_id
                message = self.env._("Less than zero after the credit note")
                yield True, message, move or self, less.invoice_id
            elif self.currency_id.is_zero(amount) and sum(lines.mapped("weight")) > 0:
                move = lines[:1].invoice_id
                yield True, self.env._("No value"), move or self, lines.invoice_id

    def _pan_problems_of_other_months(self):
        first, _last = self._pan_period()
        done = self.search(
            [
                ("company_id", "=", self.company_id.id),
                ("declaration_type", "=", self.declaration_type),
                ("year_month", "<", self.year_month),
                (
                    "year_month",
                    ">=",
                    fields.Date.to_string(first - relativedelta(months=12))[:7],
                ),
                ("state", "=", "done"),
            ]
        )
        for other in done.filtered("pan_changed"):
            if abs(other.pan_change) < self._pan_correction_from():
                continue
            message = self.env._(
                "%(month)s changed by %(amount)s after it was declared",
                month=other.year_month,
                amount=formatLang(
                    self.env, other.pan_change, currency_obj=self.currency_id
                ),
            )
            yield False, message, other, self.env["account.move"]

    # --- Confirm and done --------------------------------------------------------------

    def generate_declaration(self):
        """Without what was taken back in full"""
        result = super().generate_declaration()
        self.declaration_line_ids.filtered(
            lambda line: (
                not line.weight
                and not line.suppl_unit_qty
                and line.company_currency_id.is_zero(line.amount_company_currency)
            )
        ).unlink()
        return result

    def draft2confirmed(self):
        for declaration in self:
            companies = declaration.company_id._pan_intrastat_companies()
            declaration = declaration._pan_with_companies(companies)
            declaration._pan_check_draft()
            if not declaration.pan_date_update and not declaration.computation_line_ids:
                raise UserError(self.env._("Generate the lines first."))
            declaration._pan_check()
            blocking = declaration.pan_check_ids.filtered("blocking")
            if blocking:
                rows = [f"{row.record.display_name}: {row.message}" for row in blocking]
                raise UserError(
                    self.env._("This is still missing:\n%s", "\n".join(rows[:20]))
                )
            declaration.action = (
                "replace" if declaration.computation_line_ids else "nihil"
            )
        return super().draft2confirmed()

    def confirmed2done(self):
        for declaration in self:
            if declaration.state != "confirmed":
                raise UserError(self.env._("Confirm the declaration first."))
        result = super().confirmed2done()
        for declaration in self:
            declaration.write(
                {
                    "pan_filed": declaration._pan_values_now(),
                    "pan_date_done": fields.Datetime.now(),
                }
            )
        return result

    # --- Spreadsheet -------------------------------------------------------------------

    def _xls_computation_line_fields(self):
        return [*super()._xls_computation_line_fields(), "incoterm", "statistical"]

    def _xls_declaration_line_fields(self):
        return [*super()._xls_declaration_line_fields(), "incoterm", "statistical"]

    @api.model
    def _xls_template(self):
        report = self.env["report.intrastat_product.product_declaration_xls"]
        return {
            **super()._xls_template(),
            "incoterm": {
                "header": {"type": "string", "value": self.env._("Incoterm")},
                "line": {"value": report._render("line.incoterm_id.code or ''")},
                "width": 10,
            },
            "statistical": {
                "header": {"type": "string", "value": self.env._("Statistical Value")},
                "line": {
                    "type": "number",
                    "value": report._render("line.pan_statistical_value"),
                },
                "width": 18,
            },
        }
