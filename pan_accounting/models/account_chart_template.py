# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import models


class AccountChartTemplate(models.AbstractModel):
    _inherit = "account.chart.template"

    def _load(self, template_code, company, install_demo, force_create=True):
        result = super()._load(template_code, company, install_demo, force_create)
        company.sudo()._pan_set_follow_up()
        return result

    def _get_bank_fees_reco_account(self, company):
        """Community looks for "Bank Fees" and else takes the first expense account: on the
        Dutch chart the button Bank Fees booked on Gross wages."""
        Account = self.env["account.account"].with_company(company)
        domain = [
            *Account._check_company_domain(company.id),
            ("account_type", "in", ("expense", "expense_other")),
        ]
        for name in ("bank fee", "bank charge", "bank cost"):
            found = Account.with_context(lang="en_US").search(
                [*domain, ("name", "ilike", name)], limit=1
            )
            if found:
                return Account.browse(found.id)
        return super()._get_bank_fees_reco_account(company)

    def _pan_set_bank_fees_account(self, companies):
        """For the charts that are there already: only where Community fell back on the
        first expense account, never over somebody's own choice."""
        for company in companies.filtered("chart_template"):
            template = self.with_company(company)
            model = template.ref("bank_fees_reco", raise_if_not_found=False)
            Account = self.env["account.account"].with_company(company)
            fallback = Account.search(
                [
                    *Account._check_company_domain(company.id),
                    ("account_type", "=", "expense"),
                ],
                limit=1,
            )
            if model and model.line_ids.account_id == fallback:
                model.line_ids.account_id = template._get_bank_fees_reco_account(
                    company
                )
