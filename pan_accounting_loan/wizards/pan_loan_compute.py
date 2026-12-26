# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from dateutil.relativedelta import relativedelta

from odoo import Command, api, fields, models
from odoo.exceptions import UserError

from ..models.pan_loan import METHODS, PERIODS
from ..schedule import amortize, due_dates


class PanLoanCompute(models.TransientModel):
    _name = "pan.loan.compute"
    _description = "Compute the schedule of a loan"

    loan_id = fields.Many2one(
        "pan.loan", required=True, readonly=True, ondelete="cascade"
    )
    currency_id = fields.Many2one(related="loan_id.currency_id")
    amount = fields.Monetary(string="Amount to Repay", compute="_compute_amount")
    method = fields.Selection(
        METHODS,
        compute="_compute_terms",
        compute_sudo=False,
        precompute=True,
        store=True,
        readonly=False,
        required=True,
    )
    interest_rate = fields.Float(
        string="Yearly Interest",
        digits=(16, 4),
        compute="_compute_terms",
        compute_sudo=False,
        precompute=True,
        store=True,
        readonly=False,
    )
    months = fields.Selection(
        PERIODS,
        string="Payments",
        compute="_compute_terms",
        compute_sudo=False,
        precompute=True,
        store=True,
        readonly=False,
        required=True,
    )
    count = fields.Integer(
        string="Number of Payments",
        compute="_compute_rest",
        compute_sudo=False,
        precompute=True,
        store=True,
        readonly=False,
        required=True,
    )
    first_date = fields.Date(
        string="First Payment",
        compute="_compute_rest",
        compute_sudo=False,
        precompute=True,
        store=True,
        readonly=False,
        required=True,
    )
    end_of_month = fields.Boolean(
        string="End of Month",
        compute="_compute_terms",
        compute_sudo=False,
        precompute=True,
        store=True,
        readonly=False,
    )

    def _kept(self):
        """What is posted, or was paid before the entries start, is not computed again."""
        loan = self.loan_id
        if loan.state == "draft":
            return loan.line_ids.browse()
        return loan.line_ids.filtered(
            lambda line: line.is_booked or line.date < loan._pan_first_day()
        )

    @api.depends("loan_id")
    def _compute_amount(self):
        for wizard in self:
            wizard.amount = wizard.loan_id.amount - sum(
                wizard._kept().mapped("principal")
            )

    @api.depends("loan_id")
    def _compute_terms(self):
        """As the last time"""
        for wizard in self:
            wizard.method = wizard.loan_id.method or "annuity"
            wizard.months = wizard.loan_id.months or "1"
            wizard.interest_rate = wizard.loan_id.interest_rate
            wizard.end_of_month = wizard.loan_id.end_of_month

    @api.depends("loan_id", "months")
    def _compute_rest(self):
        for wizard in self:
            loan = wizard.loan_id
            rest = loan.line_ids - wizard._kept()
            wizard.count = wizard.count or len(rest) or 12
            wizard.first_date = min(rest.mapped("date"), default=False) or (
                loan.date and loan.date + relativedelta(months=int(wizard.months))
            )

    def action_compute(self):
        self.ensure_one()
        loan = self.loan_id
        if loan.state not in ("draft", "running"):
            raise UserError(self.env._("%s is closed.", loan.display_name))
        if not 1 <= self.count <= 1200:
            raise UserError(self.env._("Take between 1 and 1200 payments."))
        if not 0 <= self.interest_rate <= 100:
            raise UserError(self.env._("Take an interest between 0 and 100%."))
        rest = loan.line_ids - self._kept()
        if (
            not self.interest_rate
            and not loan.interest_rate
            and sum(rest.mapped("interest"))
        ):
            raise UserError(
                self.env._("The schedule has interest. Fill in the yearly interest.")
            )
        kept, months = self._kept(), int(self.months)
        days = due_dates(self.first_date, months, self.count, self.end_of_month)
        if days[0] < loan.date or (kept and days[0] <= max(kept.mapped("date"))):
            raise UserError(
                self.env._("The first payment must be after what is there already.")
            )
        rows = amortize(
            self.amount,
            self.interest_rate,
            self.method,
            months,
            self.count,
            loan.currency_id.round,
        )
        loan.write(
            {
                "interest_rate": self.interest_rate,
                "method": self.method,
                "months": self.months,
                "end_of_month": self.end_of_month,
                "line_ids": [
                    *(Command.delete(line.id) for line in loan.line_ids - kept),
                    *(
                        Command.create(
                            {"date": day, "principal": principal, "interest": interest}
                        )
                        for day, (principal, interest) in zip(days, rows, strict=True)
                    ),
                ],
            }
        )
        return {"type": "ir.actions.act_window_close"}
