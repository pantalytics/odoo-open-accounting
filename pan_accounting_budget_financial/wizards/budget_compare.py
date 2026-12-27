# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import Command, api, fields, models
from odoo.exceptions import ValidationError

from odoo.addons.mis_builder.models.mis_report_instance import (
    MODE_FIX,
    MODE_NONE,
    SRC_ACTUALS,
    SRC_CMPCOL,
    SRC_SUMCOL,
)
from odoo.addons.mis_builder_budget.models.mis_report_instance_period import (
    SRC_MIS_BUDGET_BY_ACCOUNT,
)


class FinancialBudgetCompare(models.TransientModel):
    _name = "pan.financial.budget.compare"
    _description = "Financial Budget Report"

    report_id = fields.Many2one(
        "mis.report",
        string="Report",
        required=True,
        ondelete="cascade",
        domain=[("account_model", "=", "account.account")],
        default=lambda self: self.env.ref(
            "pan_accounting.mis_report_pl", raise_if_not_found=False
        ),
    )
    budget_ids = fields.Many2many(
        "mis.budget.by.account",
        string="Budgets",
        required=True,
        domain="[('state', '!=', 'cancelled')]",
    )
    date_from = fields.Date(
        string="Start Date",
        compute="_compute_dates",
        store=True,
        readonly=False,
        required=True,
    )
    date_to = fields.Date(
        string="End Date",
        compute="_compute_dates",
        store=True,
        readonly=False,
        required=True,
    )

    @api.model
    def default_get(self, fields_list):
        """Opened from the menu: the open budgets of today."""
        values = super().default_get(fields_list)
        if "budget_ids" in fields_list and not values.get("budget_ids"):
            today = fields.Date.context_today(self)
            budgets = self.env["mis.budget.by.account"].search(
                [
                    ("state", "=", "confirmed"),
                    ("date_from", "<=", today),
                    ("date_to", ">=", today),
                    ("company_id", "=", self.env.company.id),
                ]
            )
            values["budget_ids"] = [Command.set(budgets.ids)]
        return values

    @api.depends("budget_ids")
    def _compute_dates(self):
        """The budget up to today, or all of it when it is over or has not begun."""
        today = fields.Date.context_today(self)
        for window in self:
            if window.date_from and window.date_to:
                continue
            budget = window.budget_ids[:1]
            year = budget or self.env.company._pan_fiscal_year(today)
            window.date_from, end = year["date_from"], year["date_to"]
            window.date_to = today if window.date_from <= today <= end else end

    @api.constrains("date_from", "date_to")
    def _check_dates(self):
        if any(window.date_from > window.date_to for window in self):
            raise ValidationError(self.env._("The start date is after the end date."))

    def action_open(self):
        """A report of MIS Builder that is thrown away after a day. Everybody who may read
        the budgets may open it."""
        self.ensure_one()
        budgets = self.budget_ids
        budgets.check_access("read")
        dates = {
            "mode": MODE_FIX,
            "manual_date_from": self.date_from,
            "manual_date_to": self.date_to,
        }
        instance = (
            self.env["mis.report.instance"]
            .sudo()
            .create(
                {
                    "name": self.report_id.name,
                    "report_id": self.report_id.id,
                    "temporary": True,
                    "company_id": False,
                    "multi_company": True,
                    # The books that the budgets are about, not all that are selected.
                    "company_ids": [
                        Command.set(
                            self.env["res.company"]
                            .sudo()
                            .search([("id", "child_of", budgets.company_id.ids)])
                            .ids
                        )
                    ],
                    "target_move": "posted",
                    "display_columns_description": True,
                    # A budget has no partners or journals to filter on.
                    "widget_show_filters": False,
                    "widget_show_settings_button": False,
                    "period_ids": [
                        Command.create(
                            {
                                "name": self.env._("Actual"),
                                "sequence": 0,
                                "source": SRC_ACTUALS,
                                **dates,
                            }
                        )
                    ],
                }
            )
        )
        actual = instance.period_ids
        names = {actual.name}

        def name(text):
            """MIS Builder wants another name above each column."""
            found, number = text, 1
            while found in names:
                number += 1
                found = f"{text} ({number})"
            names.add(found)
            return found

        Period = actual.browse()
        for number, budget in enumerate(budgets):
            several = f" {budget.name}" if len(budgets) > 1 else ""
            place = {"report_instance_id": instance.id}
            column = Period.create(
                {
                    **place,
                    "name": name(budget.name),
                    "sequence": 10 * number + 1,
                    "source": SRC_MIS_BUDGET_BY_ACCOUNT,
                    "source_mis_budget_by_account_id": budget.id,
                    **dates,
                }
            )
            Period.create(
                {
                    **place,
                    "name": name(self.env._("Difference") + several),
                    "sequence": 10 * number + 2,
                    "source": SRC_SUMCOL,
                    "mode": MODE_NONE,
                    "source_sumcol_accdet": True,
                    "source_sumcol_ids": [
                        Command.create({"sign": "+", "period_to_sum_id": actual.id}),
                        Command.create({"sign": "-", "period_to_sum_id": column.id}),
                    ],
                }
            )
            Period.create(
                {
                    **place,
                    "name": name(self.env._("Difference %") + several),
                    "sequence": 10 * number + 3,
                    "source": SRC_CMPCOL,
                    "mode": MODE_NONE,
                    "source_cmpcol_from_id": column.id,
                    "source_cmpcol_to_id": actual.id,
                }
            )
        # The widget looks for its report in the context.
        return (
            instance.with_env(self.env)
            .with_context(active_model=instance._name, active_id=instance.id)
            .preview()
        )
