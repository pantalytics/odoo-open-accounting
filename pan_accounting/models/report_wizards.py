# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""The ledgers open on this fiscal year up to today. OCA asks for both dates, and has the
general ledger start on 1 January whatever the fiscal year is. A default alone is not enough:
the onchange on an empty date range empties the dates."""

from odoo import fields, models


def fiscal_year_start(wizard):
    today = fields.Date.context_today(wizard)
    return wizard.env.company.compute_fiscalyear_dates(today)["date_from"]


class GeneralLedgerReportWizard(models.TransientModel):
    _inherit = "general.ledger.report.wizard"

    date_from = fields.Date(default=fiscal_year_start)


class TrialBalanceReportWizard(models.TransientModel):
    _inherit = "trial.balance.report.wizard"

    date_from = fields.Date(default=fiscal_year_start)
    date_to = fields.Date(default=fields.Date.context_today)

    def onchange_date_range_id(self):
        if self.date_range_id:
            return super().onchange_date_range_id()


class JournalLedgerReportWizard(models.TransientModel):
    _inherit = "journal.ledger.report.wizard"

    date_from = fields.Date(default=fiscal_year_start)
    date_to = fields.Date(default=fields.Date.context_today)

    def onchange_date_range_id(self):
        if self.date_range_id:
            return super().onchange_date_range_id()


class VatReportWizard(models.TransientModel):
    _inherit = "vat.report.wizard"

    date_from = fields.Date(default=fiscal_year_start)
    date_to = fields.Date(default=fields.Date.context_today)
    # By tag the report leaves out every tax without one, and counts a base once per tag.
    # By group it adds up to the journal items.
    based_on = fields.Selection(default="taxgroups")

    def onchange_date_range_id(self):
        if self.date_range_id:
            return super().onchange_date_range_id()
