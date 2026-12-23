# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

import re

from odoo import api, models

CODES = {"yyyy": "%Y", "yy": "%y", "mm": "%m", "dd": "%d"}


class AccountStatementImportSheetMapping(models.Model):
    _inherit = "account.statement.import.sheet.mapping"

    @api.model_create_multi
    def create(self, vals_list):
        return super().create([self._pan_date_format(vals) for vals in vals_list])

    def write(self, vals):
        return super().write(self._pan_date_format(vals))

    @api.model
    def _pan_date_format(self, vals):
        """DD-MM-YYYY is a date format too: OCA only knows %d-%m-%Y."""
        written = vals.get("timestamp_format")
        if not written or "%" in written:
            return vals
        code = re.sub(
            "yyyy|yy|mm|dd", lambda m: CODES[m[0].lower()], written, flags=re.IGNORECASE
        )
        return {**vals, "timestamp_format": code}
