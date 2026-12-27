# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""The bank books one amount for all that was collected on a day."""

from datetime import timedelta
from decimal import Decimal

from odoo.exceptions import UserError
from odoo.tests import tagged

from ..models.account_bank_statement_line import names
from .common import DirectDebitCommon


@tagged("post_install", "-at_install")
class TestStatement(DirectDebitCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for customer in cls.customers:
            cls.mandate(customer, pan_collected=True)

    def collected(self, *amounts, **vals):
        moves = self.env["account.move"]
        for amount, customer in zip(amounts, self.customers, strict=False):
            moves |= self.invoice(amount, customer, **vals)
        return self.collect(moves)

    def test_reference_in_a_text(self):
        self.assertTrue(names("PMTINFID: PAY/2026/00001/LOT1 X", "PAY/2026/00001/LOT1"))
        self.assertTrue(names("PAY2026 00001\nLOT1", "PAY/2026/00001/LOT1"))
        self.assertFalse(names("PAY/2026/00001/LOT12", "PAY/2026/00001/LOT1"))
        self.assertFalse(names("XPAY/2026/00001/LOT1", "PAY/2026/00001/LOT1"))
        self.assertFalse(names("A 1", "A1"))

    def test_the_amount_of_the_file(self):
        order = self.collected(100.10, 200.20, 0.01)
        self.assertEqual(
            self.balance(self.method.payment_account_id), Decimal("300.31")
        )
        line = self.bank_line(300.31, order.payment_lot_ids.name)
        self.assertTrue(line.is_reconciled)
        self.assertEqual(self.balance(self.method.payment_account_id), Decimal("0.00"))
        self.assertEqual(order.payment_ids.mapped("state"), ["paid"] * 3)
        moves = order.payment_line_ids.move_line_id.move_id
        self.assertEqual(moves.mapped("payment_state"), ["paid"] * 3)

    def test_two_files_of_the_same_amount(self):
        first, second = self.collected(100), self.collected(100)
        line = self.bank_line(100, f"SEPA INCASSO {second.payment_lot_ids.name}")
        self.assertEqual(second.payment_ids.state, "paid")
        self.assertEqual(first.payment_ids.state, "in_process")
        self.assertTrue(line.is_reconciled)

    def test_lots_of_one_day_in_one_amount(self):
        """Core and B2B are two lots. A bank can still book them as one."""
        self.customers[2].valid_mandate_id.cancel()
        self.mandate(self.customers[2], format="sepa_b2b")
        order = self.collected(100, 50, 25)
        self.assertGreater(len(order.payment_lot_ids), 1)
        self.assertTrue(self.bank_line(175, order.name).is_reconciled)

    def test_per_payment(self):
        order = self.collected(100, 50)
        payment, other = order.payment_ids
        self.assertTrue(self.bank_line(payment.amount, payment.memo).is_reconciled)
        self.assertEqual(payment.state, "paid")
        self.assertEqual(other.state, "in_process")

    def test_without_a_name_is_a_proposal(self):
        """The same amount is not proof: nothing is booked, one click is left"""
        order = self.collected(100, 50)
        day = order.payment_lot_ids.date
        line = self.bank_line(150, "SEPA INCASSO", day)
        self.assertFalse(line.is_reconciled)
        line._do_auto_reconcile_invoices()
        self.assertTrue(line.reconcile_data_info["can_reconcile"])
        line.reconcile_bank_line()
        self.assertEqual(set(order.payment_ids.mapped("state")), {"paid"})

    def test_other_amount_or_day_is_nothing(self):
        order = self.collected(100, 50)
        name, day = order.payment_lot_ids.name, order.payment_lot_ids.date
        for amount, text, when in (
            (149.99, name, day),
            (150, "SEPA", day + timedelta(30)),
        ):
            line = self.bank_line(amount, text, when)
            line._do_auto_reconcile_invoices()
            self.assertFalse(line.is_reconciled)
        self.assertEqual(set(order.payment_ids.mapped("state")), {"in_process"})

    def test_cancel_after_the_bank(self):
        order = self.collected(100)
        line = self.bank_line(100, order.payment_lot_ids.name)
        with self.assertRaisesRegex(UserError, "matched with the bank"):
            order.action_cancel()
        line.unreconcile_bank_line()
        order.action_cancel()
        self.assertEqual(order.state, "cancel")

    def test_follow_up_passes_over(self):
        invoice = self.invoice(100, days=-10)
        self.assertEqual(self.reminded(), invoice)
        order = self.collect(invoice)
        self.assertEqual(invoice.payment_state, "in_payment")
        self.assertFalse(self.reminded())
        order.action_cancel()
        self.assertEqual(self.reminded(), invoice)
