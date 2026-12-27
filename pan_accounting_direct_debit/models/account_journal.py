# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, models
from odoo.exceptions import UserError


class AccountJournal(models.Model):
    _inherit = "account.journal"

    @api.model_create_multi
    def create(self, vals_list):
        journals = super().create(vals_list)
        journals._pan_add_direct_debit()
        return journals

    def write(self, vals):
        result = super().write(vals)
        if vals.get("bank_account_id"):
            self._pan_add_direct_debit()
        return result

    def _pan_add_direct_debit(self):
        """As pan_accounting does for the credit transfer: a bank journal with an IBAN can
        collect, without anyone adding the payment method by hand."""
        method = self.env.ref(
            "account_payment_sepa_direct_debit.sepa_direct_debit",
            raise_if_not_found=False,
        )
        if not method:
            return
        Line = (
            self.env["account.payment.method.line"]
            .with_context(active_test=False)
            .sudo()
        )
        journals = self.filtered(
            lambda j: (
                j.type == "bank"
                and j.bank_account_id.acc_type == "iban"
                and (j.currency_id or j.company_id.currency_id).name == "EUR"
            )
        )
        has = Line.search(
            [("journal_id", "in", journals.ids), ("payment_method_id", "=", method.id)]
        ).journal_id
        for journal in journals - has:
            line = Line.create(
                {
                    "name": "SEPA Direct Debit",
                    "payment_method_id": method.id,
                    "journal_id": journal.id,
                    "company_id": journal.company_id.id,
                    "bank_account_link": "fixed",
                    "selectable": True,
                    "default_payment_mode": "same",
                    # The bank books what it collected on a day as one amount
                    "default_batch_booking": True,
                    # A credit note is taken off whatever its own due date is. Invoices
                    # are checked by _pan_collection_errors.
                    "no_debit_before_maturity": False,
                }
            )
            try:
                line.payment_account_id = line._pan_outstanding_account()
            except UserError:
                # No chart of accounts yet: asked for at the first order
                continue

    def _pan_fee_account(self):
        """Where the bank's fee goes: the account of the journal, or that of the bank fees
        in the chart of accounts."""
        self.ensure_one()
        account = self.default_expense_account_id
        if account:
            return account
        template = self.env["account.chart.template"].with_company(self.company_id)
        model = template.ref("bank_fees_reco", raise_if_not_found=False)
        return model.line_ids.account_id[:1] if model else account
