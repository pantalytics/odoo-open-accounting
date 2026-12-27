# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import fields, models


class AccountAccount(models.Model):
    _inherit = "account.account"

    pan_eliminate = fields.Boolean(
        string="Eliminate in Consolidation",
        help="All that is booked on this account is left out of the consolidated "
        "reports, for example a loan to another company of the group, or a "
        "participation and the capital it paid for.",
    )
