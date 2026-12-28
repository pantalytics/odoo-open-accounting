# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""A column with a budget in a MIS report. MIS Builder counts a month that is cut by the
end of a period for all of its amount in a balance, and starts every balance at nothing."""

from collections import defaultdict
from datetime import timedelta

from odoo import models
from odoo.fields import Date, Domain

from odoo.addons.mis_builder.models.aep import Accumulator
from odoo.addons.mis_builder_budget.models.mis_report_instance_period import (
    SRC_MIS_BUDGET_BY_ACCOUNT,
)
from odoo.addons.pan_accounting.models.mis_report import Aep

DAY = timedelta(days=1)


class BudgetAep(Aep):
    """The profit and loss is what is budgeted for the period. A balance is the balance of
    the books on the day before the budget, plus what is budgeted since."""

    pan_period = None

    def do_queries(self, date_from, date_to, additional_filter=None, aml_model=None):
        date_from, date_to = Date.to_date(date_from), Date.to_date(date_to)
        self._data = defaultdict(
            lambda: defaultdict(lambda: Accumulator(self._custom_fields))
        )
        for key, account_ids in self._map_account_ids.items():
            domain, mode = key
            accounts = self._account_model.browse(account_ids)
            lasting = accounts.filtered("include_initial_balance")
            for part, start, end in (
                (lasting, *self._pan_span(mode, True, date_from, date_to)),
                (accounts - lasting, *self._pan_span(mode, False, date_from, date_to)),
            ):
                if part and end:
                    self._pan_add(key, part, start, end, date_to, additional_filter)

    def _pan_span(self, mode, lasting, date_from, date_to):
        if mode == self.MODE_VARIATION:
            return date_from, date_to
        if mode == self.MODE_UNALLOCATED:
            return None, not lasting and self._fiscal_year_start(date_to) - DAY
        end = date_to if mode == self.MODE_END else date_from - DAY
        return None if lasting else self._fiscal_year_start(end), end

    def _pan_add(self, key, accounts, start, end, day, additional_filter):
        domain, mode = key
        budget = self.pan_period.source_mis_budget_by_account_id
        first = max(start or budget.date_from, budget.date_from)
        queries = []
        if first <= end:
            queries.append(
                (
                    "mis.budget.by.account.item",
                    [("date", ">=", first), ("date", "<=", end)],
                    additional_filter or [],
                )
            )
        if mode != self.MODE_VARIATION and day >= budget.date_from:
            before = [("date", "<=", min(end, budget.date_from - DAY))]
            if start:
                before.append(("date", ">=", start))
            queries.append(
                (
                    "account.move.line",
                    [*before, ("company_id", "child_of", budget.company_id.id)],
                    self.pan_period.report_instance_id._get_filter_domain(
                        "account.move.line"
                    ),
                )
            )
        rates = self._get_company_rates(day)
        for model, dates, more in queries:
            rows = (
                self.env[model]
                .with_context(active_test=False, allowed_company_ids=self.companies.ids)
                ._read_group(
                    # MIS Builder looks for the dates in a plain list.
                    [
                        *dates,
                        ("account_id", "in", accounts.ids),
                        ("company_id", "in", self.companies.ids),
                        *self._pan_domain(model, domain),
                        *more,
                    ],
                    ("account_id", "company_id"),
                    ("debit:sum", "credit:sum"),
                )
            )
            for account, company, debit, credit in rows:
                rate = rates[company.id][0]
                self._data[key][account.id].add_debit_credit(
                    (debit or 0) * rate, (credit or 0) * rate
                )


class MisReport(models.Model):
    _inherit = "mis.report"

    def _pan_aep(self, companies, currency=None):
        aep = super()._pan_aep(companies, currency)
        if period := self.env.context.get("pan_budget_period"):
            aep = BudgetAep(companies, currency, self.account_model)
            aep.pan_period = self.env["mis.report.instance.period"].browse(period)
        return aep


class MisReportInstance(models.Model):
    _inherit = "mis.report.instance"

    def _add_column(self, aep, kpi_matrix, period, label, description):
        if period.source == SRC_MIS_BUDGET_BY_ACCOUNT:
            aep = self.report_id.with_context(pan_budget_period=period.id)._prepare_aep(
                self.query_company_ids, self.currency_id
            )
        return super()._add_column(aep, kpi_matrix, period, label, description)

    def drilldown(self, arg):
        """The months behind a budgeted amount; there is one list of them."""
        action = super().drilldown(arg)
        if action and action["res_model"] == "mis.budget.by.account.item":
            action["domain"] = Domain(action["domain"]) & Domain(
                "company_id", "in", self.query_company_ids.ids
            )
            action.update(views=[[False, "list"]], view_mode="list")
        return action
