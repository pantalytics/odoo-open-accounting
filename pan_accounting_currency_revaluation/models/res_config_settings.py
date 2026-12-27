# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import fields, models

from .res_company import ACCOUNT, JOURNAL


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    pan_revaluation_journal_id = fields.Many2one(
        related="company_id.root_id.pan_revaluation_journal_id",
        readonly=False,
        domain=JOURNAL,
        check_company=True,
    )
    pan_revaluation_income_account_id = fields.Many2one(
        related="company_id.root_id.pan_revaluation_income_account_id",
        readonly=False,
        domain=ACCOUNT,
        check_company=True,
    )
    pan_revaluation_expense_account_id = fields.Many2one(
        related="company_id.root_id.pan_revaluation_expense_account_id",
        readonly=False,
        domain=ACCOUNT,
        check_company=True,
    )
