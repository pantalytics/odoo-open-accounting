# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import models

from .. import rules

# [GUIDE] annex 3: the boxes of the standard and of the reduced rate
BOXES = {
    ("2a", "standard"): ("5", "7", "8"),
    ("2a", "reduced"): ("6", "9", "10"),
    ("2b", "standard"): ("5", "7", "8"),
    ("2b", "reduced"): ("6", "9", "10"),
    ("2d", "standard"): ("13", "16", "17"),
    ("2d", "reduced"): ("14", "18", "19"),
}


class PanOssReturnXlsx(models.AbstractModel):
    _name = "report.pan_accounting_oss.report_pan_oss_return_xlsx"
    _description = "OSS Return (XLSX)"
    _inherit = "report.report_xlsx.abstract"

    def generate_xlsx_report(self, workbook, data, objects):
        """No file format is public that every tax office takes, so this is the list to type
        over, in the order and with the box numbers of the European form."""
        bold = workbook.add_format({"bold": True})
        money = workbook.add_format({"num_format": "#,##0.00"})
        day = workbook.add_format({"num_format": "yyyy-mm-dd", "align": "left"})
        for ret in objects:
            self._pan_sheet(workbook, ret, bold, money, day)

    def _pan_sheet(self, workbook, ret, bold, money, day):
        _ = self.env._
        name = ret.name
        if (
            len({r.company_id for r in ret.search([("date_from", "=", ret.date_from)])})
            > 1
        ):
            name = f"{name} {ret.company_id.id}"
        sheet = workbook.add_worksheet(name[:31])
        sheet.set_column(0, 0, 8)
        sheet.set_column(1, 3, 22)
        sheet.set_column(4, 11, 15)
        row = 0
        for title, value, style in (
            (_("VAT Number"), ret.company_id.vat or "", None),
            (_("Quarter"), rules.quarter_name(ret.date_from), None),
            (_("Currency"), "EUR", None),
            (_("Due Date"), ret.date_due, day),
            (_("Payment Reference"), ret.reference or "", None),
        ):
            sheet.write(row, 1, title, bold)
            if style:
                sheet.write_datetime(row, 2, value, style)
            else:
                sheet.write_string(row, 2, value)
            row += 1
        row += 1
        titles = (
            _("Part"),
            _("Country"),
            _("Code"),
            _("Dispatched From"),
            _("Rate"),
            _("Box"),
            _("VAT %"),
            _("Box"),
            _("Taxable Amount"),
            _("Box"),
            _("VAT"),
        )
        for column, title in enumerate(titles):
            sheet.write(row, column, title, bold)
        kinds = dict(ret.line_ids._fields["rate_type"]._description_selection(self.env))
        for part, _title, lines in ret._pan_boxes():
            for line in lines:
                row += 1
                boxes = BOXES[part, line.rate_type]
                origin = line.dispatch_vat if part == "2d" else ""
                sheet.write_string(row, 0, part)
                sheet.write_string(row, 1, line.country_id.name)
                sheet.write_string(row, 2, rules.country_code(line.country_id.code))
                sheet.write_string(row, 3, origin or "")
                sheet.write_string(row, 4, kinds[line.rate_type])
                sheet.write_string(row, 5, boxes[0])
                sheet.write_number(row, 6, line.rate)
                sheet.write_string(row, 7, boxes[1])
                sheet.write_number(row, 8, line.base, money)
                sheet.write_string(row, 9, boxes[2])
                sheet.write_number(row, 10, line.vat, money)
        row += 2
        for column, title in enumerate(
            (_("Part"), _("Country"), _("Code"), _("Quarter"), _("VAT"))
        ):
            sheet.write(row, column, title, bold)
        for line in ret.correction_ids:
            row += 1
            sheet.write_string(row, 0, "3")
            sheet.write_string(row, 1, line.country_id.name)
            sheet.write_string(row, 2, rules.country_code(line.country_id.code))
            sheet.write_string(row, 3, line.quarter_name)
            sheet.write_number(row, 4, line.vat, money)
        row += 2
        for column, title in enumerate(
            (_("Part"), _("Country"), _("Code"), "", _("Balance"))
        ):
            sheet.write(row, column, title, bold)
        for line in ret.country_ids:
            row += 1
            sheet.write_string(row, 0, "4")
            sheet.write_string(row, 1, line.country_id.name)
            sheet.write_string(row, 2, rules.country_code(line.country_id.code))
            sheet.write_number(row, 4, line.balance, money)
        row += 1
        sheet.write_string(row, 0, "5")
        sheet.write(row, 1, _("To Pay"), bold)
        sheet.write_number(row, 4, ret.amount_due, money)
        row += 1
        for text in (ret.problems, ret.warnings):
            for message in (text or "").split("\n"):
                if message:
                    row += 1
                    sheet.write_string(row, 1, message)
