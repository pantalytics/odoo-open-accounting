# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools import format_date

BOOKED = ("loan_id", "date", "principal", "interest")


class PanLoanLine(models.Model):
    _name = "pan.loan.line"
    _description = "Loan Payment"
    _inherit = ["pan.flow.fields"]
    _order = "date, id"
    _rec_name = "date"

    loan_id = fields.Many2one(
        "pan.loan", required=True, index=True, ondelete="cascade", readonly=True
    )
    loan_state = fields.Selection(related="loan_id.state", store=True)
    company_id = fields.Many2one(related="loan_id.company_id", store=True, index=True)
    partner_id = fields.Many2one(related="loan_id.partner_id", store=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    date = fields.Date(required=True)
    principal = fields.Monetary()
    interest = fields.Monetary()
    payment = fields.Monetary(compute="_compute_payment", store=True)
    remaining = fields.Monetary(
        string="Still Owed", compute="_compute_remaining", aggregator=None
    )
    move_id = fields.Many2one(
        "account.move",
        string="Entry",
        readonly=True,
        copy=False,
        index="btree_not_null",
        ondelete="set null",
    )
    payment_item_id = fields.Many2one(
        "account.move.line",
        readonly=True,
        copy=False,
        index="btree_not_null",
        ondelete="set null",
    )
    move_state = fields.Selection(related="move_id.state")
    is_booked = fields.Boolean(compute="_compute_is_booked")

    _not_negative = models.Constraint(
        "CHECK(principal >= 0 AND interest >= 0)",
        "Principal and interest cannot be less than zero.",
    )

    @api.depends("principal", "interest")
    def _compute_payment(self):
        for line in self:
            line.payment = line.principal + line.interest

    @api.depends(
        "loan_id.amount", "loan_id.line_ids.principal", "loan_id.line_ids.date"
    )
    def _compute_remaining(self):
        self.remaining = 0
        for loan in self.loan_id:
            owed = loan.amount
            for line in loan.line_ids.sorted(
                lambda line: line.date or fields.Date.today()
            ):
                owed -= line.principal
                line.remaining = owed

    @api.depends(
        "move_id.state",
        "move_id.reversal_move_ids.state",
        "move_id.reversal_move_ids.reversal_move_ids.state",
    )
    def _compute_is_booked(self):
        for line in self:
            move = line.move_id.sudo()
            line.is_booked = move.state == "posted" and not move._pan_is_reversed()

    def _pan_is_matched(self):
        """With something else than an entry of the loan itself: with the bank"""
        self.ensure_one()
        item, moves = self.sudo().payment_item_id, self.sudo().loan_id.move_ids
        others = item.matched_debit_ids.debit_move_id
        others |= item.matched_credit_ids.credit_move_id
        return bool(others.move_id - moves - moves._pan_reversals())

    # --- A payment that is in the books stays as it is ---------------------------------

    def _pan_flow_fields(self):
        return {"move_id", "payment_item_id"}

    def _pan_check_booked(self):
        if self.env.context.get("pan_loan_undo"):
            return
        if booked := self.filtered("is_booked"):
            raise UserError(
                self.env._(
                    "The payment of %s is posted. Set its entry back to draft first.",
                    format_date(self.env, booked[0].date),
                )
            )

    def _pan_changed(self, loans):
        if not self.env.context.get("pan_loan_sync_later"):
            loans._pan_sync()

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        self._pan_changed(lines.loan_id)
        return lines

    def write(self, vals):
        changed = self.browse()
        for name in BOOKED:
            if name in vals:
                field = self._fields[name]
                changed |= self.filtered(
                    lambda line, name=name, field=field: (
                        field.convert_to_record(
                            field.convert_to_cache(vals[name], line), line
                        )
                        != line[name]
                    )
                )
        changed._pan_check_booked()
        loans = changed.loan_id
        result = super().write(vals)
        if changed:
            self._pan_changed(loans | changed.loan_id)
        return result

    def unlink(self):
        if any(loan.state != "draft" for loan in self.loan_id):
            self._pan_check_booked()
        loans = self.loan_id
        result = super().unlink()
        self._pan_changed(loans.exists())
        return result

    def action_open_move(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "res_model": "account.move",
            "view_mode": "form",
            "res_id": self.move_id.id,
        }
