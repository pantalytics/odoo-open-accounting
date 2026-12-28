# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import fields, models


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    pan_three_way_match = fields.Boolean(
        related="company_id.pan_three_way_match", readonly=False
    )
    pan_match_tolerance_percent = fields.Float(
        related="company_id.pan_match_tolerance_percent", readonly=False
    )
    pan_match_tolerance_amount = fields.Monetary(
        related="company_id.pan_match_tolerance_amount",
        currency_field="company_currency_id",
        readonly=False,
    )
