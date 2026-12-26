# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import Command, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import format_date


class PanLoanRepay(models.TransientModel):
    _name = "pan.loan.repay"
    _description = "Repay a loan early"

    loan_id = fields.Many2one(
        "pan.loan", required=True, readonly=True, ondelete="cascade"
    )
    currency_id = fields.Many2one(related="loan_id.currency_id")
    date = fields.Date(required=True, default=fields.Date.context_today)
    principal = fields.Monetary(compute="_compute_principal")
    interest = fields.Monetary(string="Interest and Costs")

    def _later(self):
        """What falls away. A payment that is due on the day itself does too, unless it
        is posted."""
        return self.loan_id.line_ids.filtered(
            lambda line: (
                self.date
                and (
                    line.date > self.date
                    or (line.date == self.date and not line.is_booked)
                )
            )
        )

    @api.depends("date", "loan_id")
    def _compute_principal(self):
        for wizard in self:
            wizard.principal = sum(wizard._later().mapped("principal"))

    def _pan_take_back(self, booked):
        """Payments after this day that are posted were never made. One that is matched
        with the bank was, and one in a closed month stays."""
        moves = booked.move_id.sudo()
        fixed = booked.sudo().filtered(
            lambda line: (
                line.payment_item_id.matched_debit_ids
                or line.payment_item_id.matched_credit_ids
                or not line.move_id._can_be_unlinked()
            )
        )
        if fixed:
            raise UserError(
                self.env._(
                    "These payments are matched with the bank or in a closed period: "
                    "%s. Take a later day.",
                    ", ".join(format_date(self.env, line.date) for line in fixed),
                )
            )
        booked.with_context(pan_loan_undo=True).move_id = False
        moves.with_context(pan_loan_undo=True)._pan_take_back()

    def action_repay(self):
        self.ensure_one()
        loan, later = self.loan_id, self._later()
        if loan.state != "running":
            raise UserError(self.env._("%s is not running.", loan.display_name))
        self._pan_take_back(later.filtered("is_booked"))
        loan.write(
            {
                "line_ids": [
                    *(Command.delete(line.id) for line in later),
                    Command.create(
                        {
                            "date": self.date,
                            "principal": self.principal,
                            "interest": self.interest,
                        }
                    ),
                ]
            }
        )
        return {"type": "ir.actions.act_window_close"}
