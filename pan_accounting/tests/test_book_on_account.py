# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""Bank lines booked by a call from outside, without the reconcile screen."""

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


@tagged("post_install", "-at_install")
class TestBookOnAccount(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        cls.bank = cls.company_data["default_journal_bank"]
        cls.costs = cls.company_data["default_account_expense"]

    def bank_line(self, amount=-9.95, **vals):
        return self.env["account.bank.statement.line"].create(
            {
                "journal_id": self.bank.id,
                "date": fields.Date.context_today(self.company),
                "payment_ref": "Bank charges",
                "amount": amount,
                **vals,
            }
        )

    def other(self, line):
        return line.move_id.line_ids.filtered(
            lambda item: item.account_id != self.bank.default_account_id
        )

    def test_nothing_to_match(self):
        line = self.bank_line()
        with self.assertRaises(UserError), self.env.cr.savepoint():
            line.reconcile_bank_line()
        self.assertFalse(line.is_reconciled)

    def test_on_an_account(self):
        self.bank.suspense_account_id.reconcile = True  # OCA's "keep" needs it
        for mode in ("edit", "keep"):
            with self.subTest(mode=mode):
                self.bank.reconcile_mode = mode
                line = self.bank_line()
                line.pan_book_on_account(self.costs.id, label="Fee")
                self.assertTrue(line.is_reconciled)
                items = self.env["account.move.line"].search(
                    [("account_id", "=", self.costs.id), ("name", "=", "Fee")]
                )
                self.assertEqual(items.mapped("balance"), [9.95])
                items.name = "Done"

    def test_with_a_contact(self):
        """Not on the payable account of the contact"""
        line = self.bank_line(partner_id=self.partner_a.id)
        line.pan_book_on_account(self.costs.id)
        self.assertEqual(self.other(line).account_id, self.costs)
        self.assertEqual(self.other(line).partner_id, self.partner_a)

    def test_in_another_currency(self):
        money = self.setup_other_currency("CHF", rates=[("2016-01-01", 2.0)])
        line = self.bank_line(
            -10.0, foreign_currency_id=money.id, amount_currency=-20.0
        )
        line.pan_book_on_account(self.costs.id)
        self.assertTrue(line.is_reconciled)
        self.assertEqual(self.other(line).balance, 10.0)
        self.assertEqual(self.other(line).amount_currency, 20.0)

    def test_twice(self):
        line = self.bank_line()
        line.pan_book_on_account(self.costs.id)
        items = line.move_id.line_ids
        line.reconcile_bank_line()
        self.assertEqual(line.move_id.line_ids, items)
        with self.assertRaises(UserError):
            line.pan_book_on_account(self.costs.id)

    def test_refused(self):
        line = self.bank_line()
        strange = self.setup_other_company()["default_account_expense"]
        for account in (strange, self.bank.suspense_account_id):
            with self.assertRaises(UserError), self.env.cr.savepoint():
                line.pan_book_on_account(account.id)
        self.assertFalse(line.is_reconciled)
