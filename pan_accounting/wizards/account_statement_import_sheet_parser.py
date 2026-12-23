# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

import codecs
import re

from odoo import models
from odoo.exceptions import UserError
from odoo.tools import float_compare


class AccountStatementImportSheetParser(models.TransientModel):
    _inherit = "account.statement.import.sheet.parser"

    def _parse_lines_csv(self, mapping, data_file, currency_code):
        """OCA guesses the encoding, and takes UTF-8 with one special character in it for
        Windows-1252. A file that is valid UTF-8 is UTF-8: say so with a byte order mark."""
        try:
            data_file.decode()
        except UnicodeDecodeError:
            pass
        else:
            data_file = codecs.BOM_UTF8 + data_file.removeprefix(codecs.BOM_UTF8)
        return super()._parse_lines_csv(mapping, data_file, currency_code)

    def _parse_decimal(self, value, mapping):
        """With dot for thousands, OCA reads 1234.56 as 123456. A thousands separator
        has three digits after it, or the mapping does not fit the file. OCA also drops
        what makes an amount negative in a file from a spreadsheet: (12.34) and a real
        minus sign."""
        if isinstance(value, str):
            value = value.replace("\N{MINUS SIGN}", "-")
            if between := re.search(r"\(([^()]*\d[^()]*)\)", value):
                return -abs(self._parse_decimal(between[1], mapping))
        thousands, decimal = mapping._get_float_separators()
        if isinstance(value, str) and thousands:
            whole, *rest = value.split(decimal) if decimal else [value]
            groups = re.sub(rf"[^\d{re.escape(thousands)}]", "", whole).split(thousands)
            if any(len(group) != 3 for group in groups[1:]) or any(
                thousands in part for part in rest
            ):
                raise UserError(
                    self.env._(
                        "%(value)s does not fit the thousands and decimals separators "
                        "of %(mapping)s.",
                        value=value,
                        mapping=mapping.name,
                    )
                )
        return super()._parse_decimal(value, mapping)

    def _parse_rows(self, mapping, currency_code, data, columns):
        """Many banks put the newest transaction first. OCA sorts by day only, and then
        takes the balance of the wrong transaction as the opening and closing balance."""
        lines = super()._parse_rows(mapping, currency_code, data, columns)
        if len(lines) > 1 and self._pan_newest_first(mapping, lines):
            lines.reverse()
        return lines

    def _pan_newest_first(self, mapping, lines):
        first, last = lines[0]["timestamp"], lines[-1]["timestamp"]
        if first != last or not mapping.balance_column:
            return first > last
        # All on one day: the balance after each transaction tells the order.
        newer, older = lines[0], lines[1]
        return (
            float_compare(older["balance"] + newer["amount"], newer["balance"], 2) == 0
            and float_compare(newer["balance"] + older["amount"], older["balance"], 2)
            != 0
        )
