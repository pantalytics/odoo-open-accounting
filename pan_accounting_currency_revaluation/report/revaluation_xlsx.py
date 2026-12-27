# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import fields, models


class RevaluationXlsx(models.AbstractModel):
    _name = "report.pan_accounting_currency_revaluation.xlsx"
    _inherit = "report.report_xlsx.abstract"
    _description = "Unrealized Currency Gains and Losses (XLSX)"

    def _get_objs_for_report(self, docids, data):
        return self.env["pan.revaluation"].browse(docids)

    def generate_xlsx_report(self, workbook, data, objs):
        _ = self.env._
        bold = workbook.add_format({"bold": True})
        day = workbook.add_format({"num_format": "yyyy-mm-dd", "align": "left"})
        rate = workbook.add_format({"num_format": "0.000000"})
        for report in objs:
            own = report.company_currency_id
            money = {
                currency: workbook.add_format(
                    {"num_format": f"#,##0.{'0' * currency.decimal_places}".rstrip(".")}
                )
                for currency in report.line_ids.currency_id | own
            }
            total = workbook.add_format({"bold": True, "top": 1})
            total.set_num_format(f"#,##0.{'0' * own.decimal_places}".rstrip("."))
            sheet = workbook.add_worksheet(_("Unrealized Results"))
            sheet.set_column(0, 1, 34)
            sheet.set_column(2, 8, 18)
            sheet.write(0, 0, _("Unrealized Currency Gains/Losses"), bold)
            sheet.write(1, 0, report.company_id.display_name)
            sheet.write_datetime(2, 0, fields.Date.to_date(report.date), day)
            titles = (
                _("Company"),
                _("Account"),
                _("Currency"),
                _("Balance in Currency"),
                _("Rate"),
                _("Booked Value (%s)", own.name),
                _("Value at Closing Rate (%s)", own.name),
                _("Difference (%s)", own.name),
                _("Excluded"),
            )
            for column, title in enumerate(titles):
                sheet.write(4, column, title, bold)
            sheet.freeze_panes(5, 0)
            row = 5
            for line in report.line_ids:
                sheet.write(row, 0, line.company_id.display_name)
                sheet.write(row, 1, line.account_id.display_name)
                sheet.write(row, 2, line.currency_id.name)
                sheet.write(row, 3, line.amount_currency, money[line.currency_id])
                sheet.write(row, 4, line.rate, rate)
                sheet.write(row, 5, line.booked, money[own])
                sheet.write(row, 6, line.value, money[own])
                sheet.write(row, 7, line.difference, money[own])
                sheet.write(row, 8, _("Yes") if line.excluded else "")
                row += 1
            sheet.write(row, 0, _("Total"), bold)
            for column, name in ((5, "booked"), (6, "value"), (7, "difference")):
                kept = report.line_ids.filtered(lambda line: not line.excluded)
                sheet.write(row, column, sum(kept.mapped(name)), total)
