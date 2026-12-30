# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo.tests import tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.addons.pan_accounting_prepare import pre_init_hook


@tagged("post_install", "-at_install")
class TestPaymentMethodWithoutJournal(AccountTestInvoicingCommon):
    def test_a_used_method_leaves_its_journal(self):
        """Odoo keeps the method for the old payment. OCA refused that, and refused to be
        installed in a database where it had happened."""
        bank = self.company_data["default_journal_bank"]
        payment = self.env["account.payment"].create(
            {
                "payment_type": "outbound",
                "partner_type": "supplier",
                "partner_id": self.partner_a.id,
                "amount": 10.0,
                "journal_id": bank.id,
                "payment_method_line_id": bank.outbound_payment_method_line_ids[:1].id,
            }
        )
        payment.action_post()
        line = payment.payment_method_line_id
        line.unlink()
        self.env.flush_all()
        self.assertTrue(line.exists())
        self.assertFalse(line.journal_id)
        self.assertEqual(payment.payment_method_line_id, line)
        # what the hook writes before OCA's module is there
        self.env.cr.execute(
            "ALTER TABLE account_payment_method_line ALTER company_id DROP NOT NULL"
        )
        self.env.cr.execute(
            "UPDATE account_payment_method_line SET company_id = NULL WHERE id = %s",
            (line.id,),
        )
        pre_init_hook(self.env)
        line.invalidate_recordset()
        self.assertEqual(line.company_id, payment.company_id)
