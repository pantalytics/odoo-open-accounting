# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import models

from .res_company import setting


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    pan_tax_office_id = setting(
        "pan_tax_office_id",
        related="company_id.pan_tax_office_id",
        readonly=False,
    )
    pan_tax_closing_journal_id = setting(
        "pan_tax_closing_journal_id",
        related="company_id.pan_tax_closing_journal_id",
        readonly=False,
    )
    pan_tax_rounding_account_id = setting(
        "pan_tax_rounding_account_id",
        related="company_id.pan_tax_rounding_account_id",
        readonly=False,
    )
    pan_tax_group_account_id = setting(
        "pan_tax_group_account_id",
        related="company_id.pan_tax_group_account_id",
        readonly=False,
    )
