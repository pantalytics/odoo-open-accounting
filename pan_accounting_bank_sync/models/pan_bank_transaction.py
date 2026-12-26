# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, fields, models


class PanBankTransaction(models.Model):
    """What the bank sent, as it sent it. The transaction in the books can get another
    text or day, or be deleted: it is not to come again for that."""

    _name = "pan.bank.transaction"
    _description = "Transaction Fetched from the Bank"

    journal_id = fields.Many2one(
        "account.journal", required=True, index=True, ondelete="cascade"
    )
    unique_import_id = fields.Char(required=True)
    # Empty when somebody deleted it
    line_id = fields.Many2one(
        "account.bank.statement.line", index="btree_not_null", ondelete="set null"
    )
    date = fields.Date(required=True)
    amount = fields.Float(digits=(16, 2), help="In the currency of the payment")
    payment_ref = fields.Char()
    account_number = fields.Char()

    _unique_import_id = models.Constraint(
        "unique (journal_id, unique_import_id)",
        "This transaction was fetched already.",
    )


class AccountBankStatementLine(models.Model):
    _inherit = "account.bank.statement.line"

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        ids = {line.unique_import_id: line for line in lines if line.unique_import_id}
        if ids:
            for item in (
                self.env["pan.bank.transaction"]
                .sudo()
                .search(
                    [("unique_import_id", "in", list(ids)), ("line_id", "=", False)]
                )
            ):
                if item.journal_id == ids[item.unique_import_id].journal_id:
                    item.line_id = ids[item.unique_import_id]
        return lines
