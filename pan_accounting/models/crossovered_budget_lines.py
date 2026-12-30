# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, models


class CrossoveredBudgetLines(models.Model):
    _inherit = "crossovered.budget.lines"

    def _pan_booked(self):
        """The model and the domain of what is booked on a budget line.

        OCA looks for the analytic account in the first analytic plan only, so a budget
        on an account of any other plan stayed at zero. It also has no company in it."""
        self.ensure_one()
        company = self.company_id or self.env.company
        domain = [
            ("company_id", "child_of", company.id),
            ("date", ">=", self.date_from),
            ("date", "<=", self.date_to),
        ]
        accounts = self.general_budget_id.account_ids.ids
        if analytic := self.analytic_account_id:
            column = analytic.plan_id._column_name()
            return "account.analytic.line", [
                *domain,
                (column, "=", analytic.id),
                ("general_account_id", "in", accounts),
            ]
        return "account.move.line", [
            *domain,
            ("account_id", "in", accounts),
            ("parent_state", "=", "posted"),
        ]

    @api.depends(
        "general_budget_id.account_ids",
        "date_from",
        "date_to",
        "analytic_account_id",
        "company_id",
    )
    def _compute_practical_amount(self):
        for line in self:
            line.practical_amount = 0.0
            if line.date_from and line.date_to and line.general_budget_id.account_ids:
                model, domain = line._pan_booked()
                # On an analytic account revenue is positive, in the ledger negative.
                analytic = model == "account.analytic.line"
                field, sign = ("amount", 1) if analytic else ("balance", -1)
                rows = self.env[model]._read_group(domain, aggregates=[f"{field}:sum"])
                line.practical_amount = sign * (rows[0][0] or 0.0)

    def action_open_budget_entries(self):
        """The same items the amount is made of: not the drafts OCA adds here."""
        action = super().action_open_budget_entries()
        action["domain"] = self._pan_booked()[1]
        return action
