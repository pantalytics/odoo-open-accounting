# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import fields, models

from .res_company import EXPENSE_ACCOUNT, JOURNAL, REVENUE_ACCOUNT


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    pan_deferral_journal_id = fields.Many2one(
        related="company_id.root_id.pan_deferral_journal_id",
        readonly=False,
        domain=JOURNAL,
        check_company=True,
    )
    pan_deferred_expense_account_id = fields.Many2one(
        related="company_id.root_id.pan_deferred_expense_account_id",
        readonly=False,
        domain=EXPENSE_ACCOUNT,
        check_company=True,
    )
    pan_deferred_revenue_account_id = fields.Many2one(
        related="company_id.root_id.pan_deferred_revenue_account_id",
        readonly=False,
        domain=REVENUE_ACCOUNT,
        check_company=True,
    )
    pan_deferral_method = fields.Selection(
        related="company_id.root_id.pan_deferral_method", readonly=False, required=True
    )
    pan_deferral_generate = fields.Selection(
        related="company_id.root_id.pan_deferral_generate",
        readonly=False,
        required=True,
    )
