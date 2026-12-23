# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, models


class AccountPaymentMethodLine(models.Model):
    _inherit = "account.payment.method.line"

    @api.constrains(
        "bank_account_link",
        "journal_id",
        "variable_journal_ids",
        "payment_method_id",
        "payment_account_id",
    )
    def _check_payment_method_line(self):
        """Removing a used payment method from a journal leaves it without a journal: that
        is how Odoo keeps the old payments readable. OCA refused it."""
        removed = self.filtered(
            lambda line: line.bank_account_link == "fixed" and not line.journal_id
        )
        return super(
            AccountPaymentMethodLine, self - removed
        )._check_payment_method_line()
