# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, models


class AccountMove(models.Model):
    _inherit = "account.move"

    @api.depends("partner_id", "partner_shipping_id", "company_id", "move_type")
    def _compute_fiscal_position_id(self):
        """In the group on the day of the invoice, not on the day it is entered"""
        if not self.env["pan.l10n.nl.vat.group"].sudo().search_count([], limit=1):
            return super()._compute_fiscal_position_id()
        for move in self:
            day = move.invoice_date or move.date
            dated = move.with_context(pan_vat_group_day=day)
            super(AccountMove, dated)._compute_fiscal_position_id()
