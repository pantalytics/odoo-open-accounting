# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""Payment orders stop a bill that is not to be paid, Register Payment names it."""

from odoo import fields
from odoo.exceptions import UserError
from odoo.tests import Form, new_test_user, tagged

from .common import MatchCommon


@tagged("post_install", "-at_install")
class TestShouldBePaidPayment(MatchCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company.currency_id = cls.eur
        bank = cls.company_data["default_journal_bank"]
        Bank = cls.env["res.partner.bank"]
        bank.bank_account_id = Bank.create(
            {
                "acc_number": "NL91ABNA0417164300",
                "partner_id": cls.company.partner_id.id,
                "allow_out_payment": True,
            }
        )
        Bank.create(
            {
                "acc_number": "NL20INGB0001234567",
                "partner_id": cls.partner_a.id,
                "allow_out_payment": True,
            }
        )
        cls.books = new_test_user(
            cls.env,
            "books",
            groups="account.group_account_user,purchase.group_purchase_user",
        )
        cls.today = fields.Date.context_today(cls.company)

    def setUp(self):
        super().setUp()
        self.lines = self.order((self.hours, 10, 5), (self.hours, 4, 7)).order_line
        self.good = self.bill(("Rent", 1, 100), day=self.today)
        self.held = self.bill((self.lines[0], 10, 5), day=self.today)

    def add(self, bills):
        # account_payment_batch_oca looks for the order as the user
        action = bills.with_user(self.books).create_account_payment_line()
        return (
            self.env["account.payment.order"]
            .with_user(self.books)
            .browse(action["res_id"])
        )

    def test_payment_order(self):
        order = self.add(self.good + self.held)
        self.assertEqual(
            order.payment_line_ids.mapped("pan_should_be_paid"), [False, "no"]
        )
        with self.assertRaises(UserError) as error:
            order.draft2open()
        self.assertIn(self.held.name, str(error.exception))
        self.assertIn("not received", str(error.exception))
        self.assertNotIn(self.good.name, str(error.exception))
        self.held.with_user(self.books).pan_should_be_paid_manual = "yes"
        order.draft2open()
        order.open2generated()
        self.assertEqual(order.state, "generated")
        self.assertEqual(sum(order.payment_ids.mapped("amount")), 150)

    def test_payment_order_stops_an_exception(self):
        self.lines[0].qty_received = 9
        self.assertAnswer(self.held, "exception")
        order = self.add(self.held)
        with self.assertRaises(UserError):
            order.draft2open()
        self.lines[0].qty_received = 10
        order.draft2open()

    def test_returned_before_the_file(self):
        """Confirmed on Monday, sent back on Tuesday, the file on Wednesday"""
        self.lines[0].qty_received = 10
        order = self.add(self.held)
        order.draft2open()
        self.lines[0].qty_received = 0
        with self.assertRaises(UserError) as error:
            order.open2generated()
        self.assertIn(self.held.name, str(error.exception))
        self.assertEqual(order.state, "open")

    def test_two_bills_that_did_not_see_each_other(self):
        """Posted at the same moment by two people both say Yes. The payment order asks
        again."""
        self.lines[0].qty_received = 10
        twin = self.bill((self.lines[0], 10, 5), day=self.today)
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE account_move SET pan_should_be_paid = 'yes' WHERE id = %s",
            [twin.id],
        )
        twin.invalidate_recordset()
        self.assertEqual(twin.pan_should_be_paid, "yes")
        order = self.add(self.held + twin)
        with self.assertRaises(UserError) as error:
            order.draft2open()
        self.assertIn(twin.name, str(error.exception))
        self.assertNotIn(self.held.name + ":", str(error.exception))

    def test_credit_note_goes_along(self):
        self.lines[0].qty_received = 6
        refund = self.held._reverse_moves([{"invoice_date": self.today}])
        refund.invoice_line_ids.quantity = 4
        refund.action_post()
        # Community took it off the bill already
        order = self.add(self.held)
        order.draft2open()
        self.assertEqual(sum(order.payment_ids.mapped("amount")), 30)

    def test_setting_off(self):
        self.company.pan_three_way_match = False
        order = self.add(self.held)
        order.draft2open()

    def test_register_payment_warns(self):
        def wizard(bills):
            return Form.from_action(
                self.env(user=self.books), bills.action_register_payment()
            )

        self.assertFalse(wizard(self.good).pan_held_bills)
        form = wizard(self.good + self.held)
        self.assertEqual(form.pan_held_bills, self.held.name)
        form.save().action_create_payments()
        self.assertIn(self.held.payment_state, ("in_payment", "paid"))
        self.assertAnswer(self.held, "no", "a payment is on its way", "not received")

    def test_register_payment_names_ten(self):
        bills = self.held
        for _number in range(11):
            bills += self.bill((self.lines[1], 1, 7), day=self.today)
        wizard = (
            self.env["account.payment.register"]
            .with_context(active_model="account.move", active_ids=bills.ids)
            .create({})
        )
        self.assertTrue(wizard.pan_held_bills.endswith(" and 2 more"))

    def test_payment_undone(self):
        self.lines[0].qty_received = 10
        self.assertAnswer(self.held, "yes")
        payment = self.pay(self.held)
        self.assertAnswer(self.held, "no")
        payment.action_draft()
        payment.unlink()
        self.assertAnswer(self.held, "yes")

    def test_partly_paid(self):
        self.lines[0].qty_received = 10
        self.pay(self.held, amount=20)
        self.assertEqual(self.held.payment_state, "partial")
        self.assertAnswer(self.held, "yes")
