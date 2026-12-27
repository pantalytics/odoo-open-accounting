# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

import re

from odoo import api, models


def plain_identifier(value):
    """As it goes in the file: the bank refuses one with spaces or small letters, and the
    check on the number passes over them."""
    return re.sub(r"[^A-Za-z0-9+?/:().,']", "", value or "").upper() or False


def with_plain_identifier(vals):
    if vals.get("sepa_creditor_identifier"):
        vals = {
            **vals,
            "sepa_creditor_identifier": plain_identifier(
                vals["sepa_creditor_identifier"]
            ),
        }
    return vals


class ResCompany(models.Model):
    _inherit = "res.company"

    @api.model_create_multi
    def create(self, vals_list):
        return super().create([with_plain_identifier(vals) for vals in vals_list])

    def write(self, vals):
        return super().write(with_plain_identifier(vals))
