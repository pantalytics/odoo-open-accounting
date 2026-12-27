# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""The partner ledger is OCA's general ledger of the receivable and payable accounts per
partner. Its report has the name of the menu it came from."""

from odoo import models


class GeneralLedgerWizard(models.TransientModel):
    _inherit = "general.ledger.report.wizard"

    def _pan_is_partner_ledger(self):
        """By its accounts: the form clears the ticks that chose them"""
        self.ensure_one()
        kinds = set(self.account_ids.mapped("account_type"))
        return (
            self.grouped_by == "partners"
            and bool(kinds)
            and kinds <= {"asset_receivable", "liability_payable"}
        )

    def _prepare_report_general_ledger(self):
        return {
            **super()._prepare_report_general_ledger(),
            "pan_partner_ledger": self._pan_is_partner_ledger(),
        }

    def _get_report_view_action(self, report_type, report_name, data):
        if self._pan_is_partner_ledger():
            report_name = self.env._("Partner Ledger")
        return super()._get_report_view_action(report_type, report_name, data)


class GeneralLedgerReport(models.AbstractModel):
    _inherit = "report.account_financial_report.general_ledger"

    def _get_report_values(self, docids, data):
        return {
            **super()._get_report_values(docids, data),
            "pan_partner_ledger": data.get("pan_partner_ledger"),
        }


class GeneralLedgerXlsx(models.AbstractModel):
    _inherit = "report.a_f_r.report_general_ledger_xlsx"

    def _get_report_name(self, report, data=False):
        name = super()._get_report_name(report, data=data)
        if not (data and data.get("pan_partner_ledger")):
            return name
        company = self.env["res.company"].browse(data.get("company_id"))
        return " - ".join(
            [
                self.env._("Partner Ledger"),
                *(company and [company.name, company.currency_id.name]),
            ]
        )
