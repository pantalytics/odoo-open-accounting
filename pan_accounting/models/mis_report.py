# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""What MIS Builder leaves out when it adds up accounts."""

from collections import defaultdict

from odoo import fields, models
from odoo.exceptions import UserError
from odoo.fields import Domain

from odoo.addons.mis_builder.models.aep import AccountingExpressionProcessor

NO_CASH = "pan_no_cash"


class Aep(AccountingExpressionProcessor):
    def _pan_domain(self, model, domain):
        """A budget has no entries, so none that only changes a value either: what asks
        for those finds nothing there, and what leaves them out finds everything."""
        domain = Domain(domain)
        if NO_CASH in self.env[model]._fields:
            return domain
        return domain.map_conditions(
            lambda part: part if part.field_expr != NO_CASH else Domain(not part.value)
        )

    def done_parsing(self):
        """A branch books on the accounts of its parent company. MIS Builder looks for
        accounts of the branch itself, finds none, and shows an empty report."""
        super().done_parsing()
        for company in self.companies.filtered("parent_id"):
            model = self._account_model.with_company(company)
            mine = model._check_company_domain(company)
            for domain, found in self._account_ids_by_acc_domain.items():
                found.update(model.search(Domain.AND([domain, mine])).ids)
        for key, domains in self._map_account_domains.items():
            self._map_account_ids[key] = list(
                set().union(*(self._account_ids_by_acc_domain[d] for d in domains))
            )

    def parse_expr(self, expr):
        super().parse_expr(expr)
        # done_parsing puts ids where the domains were
        self._map_account_domains = {
            k: set(v) for k, v in self._map_account_ids.items()
        }

    def _fiscal_year_start(self, day):
        day = fields.Date.to_date(day)
        return self.companies[0].compute_fiscalyear_dates(day)["date_from"]

    def do_queries(self, date_from, date_to, additional_filter=None, aml_model=None):
        # The short way (opening balance plus the period) is right only while the period
        # stays in one fiscal year.
        start, end = map(self._fiscal_year_start, (date_from, date_to))
        self.smart_end = start == end
        asked, model = self._map_account_ids, aml_model or "account.move.line"
        others = {
            key: (tuple(self._pan_domain(model, key[0])), key[1])
            for key in asked
            if NO_CASH not in self.env[model]._fields
        }
        if others:
            self._map_account_ids = defaultdict(list)
            for key, accounts in asked.items():
                self._map_account_ids[others[key]] += accounts
        try:
            super().do_queries(date_from, date_to, additional_filter, aml_model)
        finally:
            self._map_account_ids = asked
        for key, other in others.items():
            self._data[key] = self._data[other]

    def get_aml_domain_for_dates(self, date_from, date_to, mode):
        """A balance at the end of a period is about the fiscal year of that end."""
        if mode in (self.MODE_END, self.MODE_UNALLOCATED):
            date_from = date_to
        return super().get_aml_domain_for_dates(date_from, date_to, mode)

    def get_aml_domain_for_expr(self, expr, date_from, date_to, account_id=None):
        """Each part of the expression with its own dates, so the journal items behind
        a figure add up to that figure."""
        parts = []
        for match in self._ACC_RE.finditer(expr):
            accounts = self._account_ids_by_acc_domain[
                self._parse_match_object(match)[3]
            ]
            if account_id and account_id not in accounts:
                continue
            parts.append(
                super().get_aml_domain_for_expr(
                    match.group(0), date_from, date_to, account_id
                )
            )
        return Domain.OR(parts)


class MisReport(models.Model):
    _inherit = "mis.report"

    def _prepare_aep(self, companies, currency=None):
        self.ensure_one()
        aep = self._pan_aep(companies, currency)
        for expression in self.all_kpi_ids.expression_ids:
            if expression.name:
                aep.parse_expr(expression.name)
        aep.done_parsing()
        return aep

    def _pan_aep(self, companies, currency=None):
        if not currency and len(companies.currency_id) > 1:
            raise UserError(
                self.env._(
                    "The selected companies keep their books in different currencies. "
                    "Select companies with the same currency."
                )
            )
        return Aep(companies, currency, self.account_model)


class MisReportInstance(models.Model):
    _inherit = "mis.report.instance"

    def _add_column(self, aep, kpi_matrix, period, label, description):
        """A balance sheet is about one day."""
        if description and self.report_id == self.env.ref(
            "pan_accounting.mis_report_bs", raise_if_not_found=False
        ):
            description = self._format_date(period.date_to)
        return super()._add_column(aep, kpi_matrix, period, label, description)

    def drilldown(self, arg):
        action = super().drilldown({**arg, "account_id": None})
        if action:
            action["name"] = self._get_drilldown_action_name(arg)
            period = self.env["mis.report.instance.period"].browse(arg["period_id"])
            aep = self.report_id._pan_aep(self.query_company_ids, self.currency_id)
            aep.parse_expr(arg["expr"])
            aep.done_parsing()
            domain = aep.get_aml_domain_for_expr(
                arg["expr"], period.date_from, period.date_to, arg.get("account_id")
            )
            domain = aep._pan_domain(action["res_model"], domain)
            more = period._get_additional_move_line_filter()
            action["domain"] = Domain.AND([domain, more]) if more else domain
        return action
