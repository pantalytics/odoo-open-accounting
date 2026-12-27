# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, fields, models
from odoo.exceptions import UserError


class PanCollectionReturn(models.TransientModel):
    _name = "pan.collection.return"
    _description = "Collection Returned by the Bank"
    _inherit = ["pan.own.source"]
    _pan_source = "payment_id"

    payment_id = fields.Many2one("account.payment", required=True, readonly=True)
    company_id = fields.Many2one(related="payment_id.company_id")
    journal_id = fields.Many2one(related="payment_id.journal_id")
    partner_id = fields.Many2one(related="payment_id.partner_id")
    currency_id = fields.Many2one(related="payment_id.currency_id")
    amount = fields.Monetary(related="payment_id.amount")
    date = fields.Date(
        string="Return Date",
        required=True,
        compute="_compute_date",
        store=True,
        precompute=True,
        readonly=False,
    )
    reason_id = fields.Many2one("payment.return.reason", string="Reason", required=True)
    pan_ends_mandate = fields.Boolean(related="reason_id.pan_ends_mandate")
    fee = fields.Monetary(string="Bank Charges")
    fee_account_id = fields.Many2one(
        "account.account",
        string="Charges Account",
        compute="_compute_fee_account_id",
        store=True,
        precompute=True,
        readonly=False,
        domain="[('company_ids', 'parent_of', company_id), "
        "('account_type', 'in', ('expense', 'expense_direct_cost', 'expense_other'))]",
    )
    bank_line_id = fields.Many2one(
        "account.bank.statement.line",
        string="Bank Transaction",
        compute="_compute_bank_line_id",
        store=True,
        precompute=True,
        readonly=False,
        domain="[('journal_id', '=', journal_id), ('is_reconciled', '=', False), "
        "('amount', '<', 0)]",
    )

    @api.depends("payment_id")
    def _compute_fee_account_id(self):
        for wizard in self:
            wizard.fee_account_id = wizard.journal_id._pan_fee_account()

    @api.depends("payment_id", "fee")
    def _compute_bank_line_id(self):
        for wizard in self:
            # A bank can refuse it before the collection date
            sent = wizard.payment_id.payment_order_id.date_generated
            lines = self.env["account.bank.statement.line"].search(
                [
                    ("journal_id", "=", wizard.journal_id.id),
                    ("is_reconciled", "=", False),
                    ("amount", "=", -(wizard.amount + wizard.fee)),
                    ("date", ">=", sent),
                ]
            )
            wizard.bank_line_id = lines if len(lines) == 1 else False

    @api.depends("bank_line_id")
    def _compute_date(self):
        for wizard in self:
            wizard.date = wizard.bank_line_id.date or fields.Date.context_today(wizard)

    def action_register(self):
        self.ensure_one()
        if not self.payment_id.pan_can_return:
            raise UserError(
                self.env._(
                    "%s was not sent to the bank, or was returned already.",
                    self.payment_id.display_name,
                )
            )
        if self.fee < 0:
            raise UserError(self.env._("The bank charges cannot be negative."))
        line = self.bank_line_id
        total = self.amount + self.fee
        if line and (
            line.is_reconciled
            or line.journal_id != self.journal_id
            or self.currency_id.compare_amounts(-line.amount, total)
        ):
            raise UserError(
                self.env._(
                    "The bank transaction is not the amount of the collection and the "
                    "charges, or is reconciled already."
                )
            )
        returned = self.env["payment.return"]._pan_register(
            self.payment_id,
            self.date,
            reason=self.reason_id,
            fee=self.fee,
            account=self.fee_account_id,
        )
        if line and line._pan_put(returned._pan_outstanding_items()):
            line.reconcile_bank_line()
        return {"type": "ir.actions.act_window_close"}
