# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, models


class TrialBalanceReportWizard(models.TransientModel):
    _inherit = "trial.balance.report.wizard"

    @api.depends("date_from", "company_id")
    def _compute_fy_start_date(self):
        """OCA takes the closing day in the settings of the company. A long or short year,
        and the year of the parent company of a branch, are not in there. With the wrong
        start, the result of last year is not in the line for earlier results."""
        self._pan_fy_start()


class GeneralLedgerReportWizard(models.TransientModel):
    _inherit = "general.ledger.report.wizard"

    @api.depends("date_from", "company_id")
    def _compute_fy_start_date(self):
        """The same as in the trial balance"""
        self._pan_fy_start()


class FinancialReportWizard(models.AbstractModel):
    _inherit = "account_financial_report_abstract_wizard"

    def _pan_fy_start(self):
        for wizard in self:
            company = wizard.company_id._origin or self.env.company
            wizard.fy_start_date = (
                wizard.date_from
                and company._pan_fiscal_year(wizard.date_from)["date_from"]
            )
