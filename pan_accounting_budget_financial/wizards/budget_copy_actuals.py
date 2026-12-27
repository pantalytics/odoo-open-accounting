# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from calendar import monthrange
from fractions import Fraction

from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import ValidationError


class FinancialBudgetCopyActuals(models.TransientModel):
    _name = "pan.financial.budget.copy.actuals"
    _description = "Copy Actuals to a Budget"

    budget_id = fields.Many2one(
        "mis.budget.by.account", string="Budget", required=True, ondelete="cascade"
    )
    years = fields.Integer(string="Years Back", default=1, required=True)
    date_from = fields.Date(string="Actuals From", compute="_compute_dates")
    date_to = fields.Date(string="Actuals To", compute="_compute_dates")
    percentage = fields.Float(string="Change in %", digits=(16, 2))

    @api.depends("budget_id", "years")
    def _compute_dates(self):
        for window in self:
            months = window._pan_source_months()
            window.date_from = months and months[0][0]
            window.date_to = months and months[-1][1]

    @api.constrains("years", "percentage")
    def _check_values(self):
        for window in self:
            if window.years < 1:
                raise ValidationError(self.env._("Go back one year or more."))
            if window.percentage < -100:
                raise ValidationError(self.env._("A decrease is 100% at most."))

    def _pan_source_months(self):
        """The same months of an earlier year; the end of February stays the end."""
        back = relativedelta(years=max(self.years, 1))
        months = []
        for start, end in self.budget_id._pan_months():
            last = end.day == monthrange(end.year, end.month)[1]
            months.append(
                (start - back, end - back + relativedelta(day=31 if last else end.day))
            )
        return months

    def action_copy(self):
        self.ensure_one()
        budget = self.budget_id
        budget._pan_check_draft()
        company = budget.company_id
        months = self._pan_source_months()
        factor = 1 + Fraction(str(round(self.percentage, 2))) / 100
        amounts = {}
        for number, (start, end) in enumerate(months):
            rows = self.env["account.move.line"]._read_group(
                [
                    ("parent_state", "=", "posted"),
                    ("company_id", "child_of", company.id),
                    ("account_id.internal_group", "in", ("income", "expense")),
                    ("date", ">=", start),
                    ("date", "<=", end),
                ],
                ("account_id",),
                ("balance:sum",),
            )
            for account, balance in rows:
                row = amounts.setdefault(account, [Fraction(0)] * len(months))
                balance = Fraction(str(company.currency_id.round(balance)))
                row[number] = balance * factor * account._pan_budget_sign()
        budget._pan_set_lines(
            {account: budget._pan_round(row) for account, row in amounts.items()}
        )
        return {"type": "ir.actions.act_window_close"}


class FinancialBudget(models.Model):
    _inherit = "mis.budget.by.account"

    def _pan_set_lines(self, amounts):
        """Per account the amounts of all months. Other accounts stay as they are."""
        self.ensure_one()
        lines = {line.account_id: line for line in self.pan_line_ids}
        missing = [account for account in amounts if account not in lines]
        for line in self.env["pan.financial.budget.line"].create(
            [{"budget_id": self.id, "account_id": account.id} for account in missing]
        ):
            lines[line.account_id] = line
        for account, row in amounts.items():
            lines[account]._pan_set_months(dict(enumerate(row)), everything=True)
