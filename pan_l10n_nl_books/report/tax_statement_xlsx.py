# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import models


class TaxStatementXlsx(models.AbstractModel):
    _inherit = "report.l10n_nl_tax_statement.report_tax_statement_xlsx"

    def _generate_report_content(self, obj, report_data):
        """What is not on the return is on the sheet too"""
        res = super()._generate_report_content(obj, report_data)
        if not obj.pan_ready:
            sheet = report_data["sheet"]
            title = self.env._("Before you file")
            report_data["row_pos"] += 2
            sheet.write_string(
                report_data["row_pos"], 1, title, report_data["formats"]["bold"]
            )
            for message in obj.pan_check_messages.split("\n"):
                report_data["row_pos"] += 1
                sheet.write_string(report_data["row_pos"], 1, message)
        return res
