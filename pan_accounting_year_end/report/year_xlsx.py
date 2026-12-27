# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

import re

from odoo import models


class YearXlsx(models.AbstractModel):
    _name = "report.pan_accounting_year_end.xlsx"
    _inherit = "report.report_xlsx.abstract"
    _description = "Year-End Report (XLSX)"

    def _get_objs_for_report(self, docids, data):
        return self.env["pan.year.report"].browse(docids)

    def generate_xlsx_report(self, workbook, data, objs):
        for report in objs:
            self._pan_write(workbook, report)

    def _pan_write(self, workbook, report):
        decimals = report.currency_id.decimal_places
        money = "#,##0" + ("." + "0" * decimals if decimals else "")
        base = {
            "line": {},
            "item": {"font_color": "#555555"},
            "section": {"bold": True},
            "subtotal": {"bold": True},
            "total": {"bold": True, "top": 1},
            "alert": {"bold": True, "font_color": "#B00020"},
        }
        shapes = {
            "text": {},
            "money": {"num_format": money},
            "date": {"num_format": 14},
        }
        looks = {
            (kind, shape): workbook.add_format({**look, **shapes[shape]})
            for kind, look in base.items()
            for shape in shapes
        }
        bold = workbook.add_format({"bold": True})
        head = workbook.add_format({"bold": True, "bottom": 1})
        head_money = workbook.add_format({"bold": True, "bottom": 1, "align": "right"})
        companies = ", ".join(report.company_ids.mapped("display_name"))
        for page in report._pan_sheets():
            # Excel: no more than 31 characters, and not these
            sheet = workbook.add_worksheet(
                re.sub(r"[\[\]:*?/\\]", " ", page["name"])[:31]
            )
            sheet.set_landscape()
            sheet.fit_to_pages(1, 0)
            sheet.set_column(0, 0, 44)
            sheet.set_column(1, 9, 18)
            sheet.write_string(0, 0, page["title"], bold)
            sheet.write_string(1, 0, companies)
            sheet.write_string(
                2, 0, f"{report._pan_period()} ({report.currency_id.name})"
            )
            row = 4
            for block in page["blocks"]:
                if block["title"]:
                    sheet.write_string(row, 0, block["title"], bold)
                    row += 1
                for column, (name, shape) in enumerate(block["columns"]):
                    sheet.write_string(
                        row, column, name, head_money if shape == "money" else head
                    )
                row += 1
                for kind, cells in block["rows"]:
                    for column, value in enumerate(cells):
                        shape = block["columns"][column][1]
                        look = looks[kind, shape]
                        if value is None or value is False or value == "":
                            sheet.write_blank(row, column, None, look)
                        elif shape == "money":
                            value = report.currency_id.round(value) + 0.0
                            sheet.write_number(row, column, value, look)
                        elif shape == "date":
                            sheet.write_datetime(row, column, value, look)
                        else:
                            # A label can start with "=": it stays text
                            sheet.write_string(row, column, str(value), look)
                    row += 1
                row += 1
