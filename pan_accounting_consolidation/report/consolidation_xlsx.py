# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import models


class ConsolidationXlsx(models.AbstractModel):
    _name = "report.pan_accounting_consolidation.xlsx"
    _inherit = "report.report_xlsx.abstract"
    _description = "Consolidated Reports (XLSX)"

    def _get_objs_for_report(self, docids, data):
        return self.env["pan.consolidation"].browse(docids)

    def generate_xlsx_report(self, workbook, data, objs):
        for report in objs:
            digits = report.currency_id.decimal_places
            number = f"#,##0.{'0' * digits}" if digits else "#,##0"
            bold = workbook.add_format({"bold": True})
            head = workbook.add_format({"bold": True, "align": "right"})
            money = {
                0: workbook.add_format({"num_format": number}),
                1: workbook.add_format({"num_format": number, "bold": True, "top": 1}),
            }
            content = report._pan_data()
            for part in content["reports"]:
                sheet = workbook.add_worksheet(part["title"][:31])
                sheet.set_column(0, 0, 34)
                sheet.set_column(1, len(content["columns"]), 18)
                sheet.write(0, 0, part["title"], bold)
                sheet.write(1, 0, f"{part['period']}, {report.currency_id.name}")
                for column, (_key, name) in enumerate(content["columns"], start=1):
                    sheet.write(3, column, name, head)
                sheet.freeze_panes(4, 1)
                for row, line in enumerate(part["rows"], start=4):
                    sheet.write(row, 0, line["name"], bold if line["level"] else None)
                    for column, (key, _name) in enumerate(content["columns"], start=1):
                        sheet.write(
                            row, column, line["amounts"][key], money[line["level"]]
                        )
