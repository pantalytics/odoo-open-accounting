# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import fields, models


class AccountAccount(models.Model):
    _inherit = "account.account"

    pan_revaluation = fields.Selection(
        [("yes", "Always"), ("no", "Never")],
        string="Currency Revaluation",
        help="Empty: receivables, payables, bank and credit cards, and other balance "
        "sheet accounts that have a foreign currency of their own.",
    )
