# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

import re

from odoo import api, fields, models
from odoo.exceptions import UserError

# Also as a Dutch (jjjj) and a French (aaaa) file or bank writes it
YEARS = {"yyyy": "%Y", "yy": "%y", "jjjj": "%Y", "jj": "%y", "aaaa": "%Y", "aa": "%y"}
CODES = {**YEARS, "mm": "%m", "m": "%m", "dd": "%d", "d": "%d"}


class AccountStatementImportSheetMapping(models.Model):
    _inherit = "account.statement.import.sheet.mapping"

    # Debit here is debit in the books, so money that came in. On the statement of a bank
    # Debit is what was paid: taken by that name, every amount had the wrong sign.
    amount_debit_column = fields.Char(
        string="Received column", help="The column with the money that came in"
    )
    amount_credit_column = fields.Char(
        string="Paid column", help="The column with the money that was paid"
    )

    @api.model_create_multi
    def create(self, vals_list):
        return super().create([self._pan_date_format(vals) for vals in vals_list])

    def write(self, vals):
        return super().write(self._pan_date_format(vals))

    @api.model
    def _pan_date_format(self, vals):
        """DD-MM-YYYY is a date format too: OCA only knows %d-%m-%Y."""
        written = vals.get("timestamp_format")
        if not written:
            return vals
        if "%" in written:
            code = re.sub(
                r"(?<!%)(jjjj|jj|aaaa|aa)",
                lambda m: YEARS[m[0].lower()],
                written,
                flags=re.IGNORECASE,
            )
            return {**vals, "timestamp_format": code}
        # JJ is the day in French and the year in Dutch, that has DD for the day
        codes = (
            CODES if re.search("d", written, re.IGNORECASE) else {**CODES, "jj": "%d"}
        )
        code = re.sub(
            r"hh([:.])mm(?:([:.])ss)?",
            lambda m: f"%H{m[1]}%M" + (f"{m[2]}%S" if m[2] else ""),
            written,
            flags=re.IGNORECASE,
        )
        code = re.sub(
            r"%.|y+|m+|d+|j+|a+",
            lambda m: codes.get(m[0].lower(), m[0]),
            code,
            flags=re.IGNORECASE,
        )
        if not all(re.search(f"%[{part}]", code) for part in ("d", "m", "Yy")):
            raise UserError(
                self.env._(
                    "%(written)s is not a date format. Write it as %(example)s.",
                    written=written,
                    example=self.env._("DD-MM-YYYY"),
                )
            )
        return {**vals, "timestamp_format": code}

    def _pan_date_words(self):
        """The date format as somebody writes it, and not with % signs"""
        day, month, year = self.env._("DD-MM-YYYY").split("-")
        words = {"d": day, "m": month, "Y": year, "y": year[:2]}
        words.update({"H": "HH", "M": "MM", "S": "SS"})
        return re.sub(
            r"%-?(.)", lambda m: words.get(m[1], m[1]), self.timestamp_format or ""
        )
