# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import fields, models


class PanBankTransaction(models.Model):
    """What the bank sent, as it sent it. The transaction in the books can get another
    text or day, or be deleted: it is not to come again for that."""

    _name = "pan.bank.transaction"
    _description = "Transaction Fetched from the Bank"

    journal_id = fields.Many2one(
        "account.journal", required=True, index=True, ondelete="cascade"
    )
    unique_import_id = fields.Char(required=True)
    date = fields.Date(required=True)
    amount = fields.Float(digits=(16, 2))
    payment_ref = fields.Char()
    account_number = fields.Char()

    _unique_import_id = models.Constraint(
        "unique (journal_id, unique_import_id)",
        "This transaction was fetched already.",
    )
