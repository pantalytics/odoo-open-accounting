# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import models


class PosSession(models.Model):
    _inherit = "pos.session"

    def _check_invoices_are_posted(self):
        """An invoice that was never posted as it waits for a VAT number is for the
        accountant, who has a to-do for it. Also when the number is there by now: who
        closes the register cannot post it."""
        drafts = (
            self._get_closed_orders()
            .sudo()
            .account_move.filtered(lambda move: move.state != "posted")
        )
        waiting = drafts.filtered(
            lambda move: (
                move.state == "draft"
                and not move.posted_before
                and move.move_type == "out_invoice"
                and move.invoice_line_ids.tax_ids.filtered("pan_needs_vat")
            )
        )
        if drafts != waiting:
            return super()._check_invoices_are_posted()
