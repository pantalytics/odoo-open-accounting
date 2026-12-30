# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, models


class AccountJournal(models.Model):
    _inherit = "account.journal"

    @api.model_create_multi
    def create(self, vals_list):
        journals = super().create(vals_list)
        journals._pan_add_sepa_transfer()
        return journals

    def write(self, vals):
        result = super().write(vals)
        if vals.get("bank_account_id"):
            self._pan_add_sepa_transfer()
        return result

    def _pan_add_sepa_transfer(self):
        """A bank journal with an IBAN can pay vendors with a SEPA file, without anyone
        adding the payment method by hand."""
        method = self.env.ref(
            "account_payment_sepa_credit_transfer.sepa_credit_transfer",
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
            manual = journal.outbound_payment_method_line_ids.filtered(
                lambda m: m.code == "manual"
            )[:1]
            Line.create(
                {
                    "name": "SEPA Credit Transfer",
                    "payment_method_id": method.id,
                    "journal_id": journal.id,
                    "company_id": journal.company_id.id,
                    "bank_account_link": "fixed",
                    "payment_account_id": manual.payment_account_id.id,
                    "selectable": True,
                    # Bills without a payment method are offered too.
                    "default_payment_mode": "same_or_null",
                }
            )
