# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from itertools import product

from dateutil.relativedelta import relativedelta

from odoo import Command, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import format_date

MONTHS = {"month": 1, "quarter": 3, "year": 12}
MOST_LINES = 5000


class PanBudgetGenerate(models.TransientModel):
    _name = "pan.budget.generate"
    _description = "Generate Budgets"

    name = fields.Char(
        string="Budget Name", required=True, default=lambda self: self.env._("Budget")
    )
    company_id = fields.Many2one(
        "res.company", required=True, default=lambda self: self.env.company
    )
    date_from = fields.Date(string="Start Date", required=True)
    date_to = fields.Date(string="End Date", required=True)
    period = fields.Selection(
        selection=[("month", "Month"), ("quarter", "Quarter"), ("year", "Year")],
        required=True,
        default="month",
    )
    budget_type = fields.Selection(
        selection=lambda self: (
            self.env["crossovered.budget"]._fields["budget_type"].selection
        ),
        required=True,
        default="expense",
    )
    plan_ids = fields.Many2many(
        "account.analytic.plan",
        string="Analytic Plans",
        required=True,
        domain=[("parent_id", "=", False)],
    )

    @api.model
    def default_get(self, fields_list):
        """The fiscal year that comes after this one is what gets planned."""
        defaults = super().default_get(fields_list)
        today = fields.Date.context_today(self)
        year = self.env.company.compute_fiscalyear_dates(today)
        year = self.env.company.compute_fiscalyear_dates(
            year["date_to"] + relativedelta(days=1)
        )
        defaults.setdefault("date_from", year["date_from"])
        defaults.setdefault("date_to", year["date_to"])
        return defaults

    def _periods(self):
        """From the start date, each of a month, quarter or year; the last ends at the end
        date."""
        step, start = MONTHS[self.period], self.date_from
        number = 1
        while start <= self.date_to:
            # Counted from the first day each time: 31 January, 28 February, 31 March.
            following = self.date_from + relativedelta(months=step * number)
            yield start, min(following - relativedelta(days=1), self.date_to)
            start, number = following, number + 1

    def _period_name(self, start, end):
        whole = start.day == 1 and end == start + relativedelta(
            months=MONTHS[self.period], days=-1
        )
        if whole and self.period == "month":
            return format_date(self.env, start, date_format="LLLL yyyy")
        if whole and self.period == "quarter" and start.month % 3 == 1:
            return format_date(self.env, start, date_format="QQQ yyyy")
        if whole and self.period == "year" and start.month == 1:
            return str(start.year)
        return f"{format_date(self.env, start)} - {format_date(self.env, end)}"

    def action_split(self):
        self.ensure_one()
        if self.date_from > self.date_to:
            raise UserError(self.env._("The start date is after the end date."))
        accounts = [
            self.env["account.analytic.account"].search(
                [
                    ("plan_id", "child_of", plan.id),
                    ("company_id", "in", [False, *self.company_id.parent_ids.ids]),
                ]
            )
            for plan in self.plan_ids
        ]
        for plan, found in zip(self.plan_ids, accounts):
            if not found:
                raise UserError(
                    self.env._("%s has no analytic accounts.", plan.display_name)
                )
        periods = list(self._periods())
        count = len(periods)
        for found in accounts:
            count *= len(found)
        if count > MOST_LINES:
            raise UserError(
                self.env._(
                    "This makes %(count)s budget lines. Choose fewer plans or a shorter "
                    "time: %(most)s at most.",
                    count=count,
                    most=MOST_LINES,
                )
            )
        columns = [plan._column_name() for plan in self.plan_ids]
        combinations = [
            dict(zip(columns, (account.id for account in row)))
            for row in product(*accounts)
        ]
        budgets = self.env["crossovered.budget"].create(
            [
                {
                    "name": f"{self.name} {self._period_name(start, end)}",
                    "company_id": self.company_id.id,
                    "budget_type": self.budget_type,
                    "date_from": start,
                    "date_to": end,
                    "crossovered_budget_line_ids": [
                        Command.create(
                            {
                                **combination,
                                "date_from": start,
                                "date_to": end,
                                "planned_amount": 0.0,
                            }
                        )
                        for combination in combinations
                    ],
                }
                for start, end in periods
            ]
        )
        action = self.env["ir.actions.act_window"]._for_xml_id(
            "pan_accounting_budget_analytic.pan_budget_action"
        )
        action["domain"] = [("id", "in", budgets.ids)]
        return action
