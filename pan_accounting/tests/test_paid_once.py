# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""A bill is paid once, and nobody who paid gets a reminder."""

from dateutil.relativedelta import relativedelta

from odoo import Command, fields
from odoo.exceptions import UserError
from odoo.tests import new_test_user, tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


@tagged("post_install", "-at_install")
class TestPaidOnce(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        eur = cls.env.ref("base.EUR")
        eur.active = True
        cls.company.currency_id = eur
        cls.company._pan_set_follow_up()
        cls.bank = cls.company_data["default_journal_bank"]
        Bank = cls.env["res.partner.bank"]
        cls.bank.bank_account_id = Bank.create(
            {
                "acc_number": "NL91ABNA0417164300",
                "partner_id": cls.company.partner_id.id,
                "allow_out_payment": True,
            }
        )
        cls.account = Bank.create(
            {
                "acc_number": "NL20INGB0001234567",
                "partner_id": cls.partner_b.id,
                "allow_out_payment": True,
            }
        )
        cls.partner_a.email = "customer@example.com"
        cls.bookkeeper = new_test_user(
            cls.env,
            login="pan_paid_once",
            groups="base.group_user,account.group_account_user",
            company_id=cls.company.id,
            company_ids=[Command.set(cls.company.ids)],
        )
        # As in a new database: a payment has no entry until the bank says it is done.
        cls.bank._get_available_payment_method_lines(
            "inbound"
        ).payment_account_id = False
        cls.bank._get_available_payment_method_lines(
            "outbound"
        ).payment_account_id = False
        cls.today = fields.Date.context_today(cls.company)
        cls.env = cls.env(
            user=cls.bookkeeper, context={"allowed_company_ids": cls.company.ids}
        )

    def book(self, move_type, amount, ref="BILL", **vals):
        day = self.today - relativedelta(days=15)
        vendor = move_type == "in_invoice"
        move = self.env["account.move"].create(
            {
                "move_type": move_type,
                "partner_id": (self.partner_b if vendor else self.partner_a).id,
                "invoice_date": day,
                "invoice_payment_term_id": False,
                "invoice_date_due": day,
                "ref": ref,
                "partner_bank_id": self.account.id if vendor else False,
                "invoice_line_ids": [
                    Command.create(
                        {"name": "Work", "price_unit": amount, "tax_ids": []}
                    )
                ],
                **vals,
            }
        )
        move.action_post()
        return move

    def order(self, bill):
        return self.env["account.payment.order"].browse(
            bill.create_account_payment_line()["res_id"]
        )

    def pay(self, move, **vals):
        return (
            self.env["account.payment.register"]
            .with_context(active_model="account.move", active_ids=move.ids)
            .create({"journal_id": self.bank.id, **vals})
            ._create_payments()
        )

    # Bills ---------------------------------------------------------------------

    def test_bill_on_an_order(self):
        """In every state of the order."""
        bill = self.book("in_invoice", 100.0)
        order = self.order(bill)
        for step in ("draft2open", "open2generated", "generated2uploaded"):
            with self.assertRaises(UserError):
                bill.create_account_payment_line()
            getattr(order, step)()
        self.assertEqual(bill.payment_state, "in_payment")
        with self.assertRaisesRegex(UserError, bill.name):
            bill.create_account_payment_line()

    def test_registered_payment(self):
        bill, other = (
            self.book("in_invoice", 100.0),
            self.book("in_invoice", 50.0, "OTHER"),
        )
        self.pay(bill)
        self.assertEqual(bill.payment_state, "in_payment")
        with self.assertRaisesRegex(UserError, bill.name):
            (bill + other).create_account_payment_line()
        self.assertFalse(other.line_ids.payment_line_ids)

    def test_paid_while_on_an_order(self):
        bill = self.book("in_invoice", 100.0)
        order = self.order(bill)
        self.pay(bill)
        with self.assertRaisesRegex(UserError, "paid already"):
            order.draft2open()

    def test_paid_after_the_order_was_confirmed(self):
        bill = self.book("in_invoice", 100.0)
        order = self.order(bill)
        order.draft2open()
        self.pay(bill)
        with self.assertRaisesRegex(UserError, "paid already"):
            order.open2generated()

    def test_no_longer_posted(self):
        """Back in draft or cancelled, before and after the order was confirmed"""
        for cancel, confirmed in ((0, 0), (1, 0), (0, 1), (1, 1)):
            bill = self.book("in_invoice", 100.0, f"BILL {cancel}{confirmed}")
            order = self.order(bill)
            if confirmed:
                order.draft2open()
            bill.button_draft()
            if cancel:
                bill.button_cancel()
            with (
                self.assertRaisesRegex(UserError, "not posted"),
                self.env.cr.savepoint(),
            ):
                order.open2generated() if confirmed else order.draft2open()
            order.action_cancel()

    def test_other_vendor(self):
        """The bill got another vendor, before and after the order was confirmed"""
        for confirmed in (False, True):
            bill = self.book("in_invoice", 100.0, f"BILL {confirmed}")
            order = self.order(bill)
            if confirmed:
                order.draft2open()
            bill.button_draft()
            bill.partner_id = self.partner_a
            bill.partner_bank_id = False
            bill.action_post()
            with (
                self.assertRaisesRegex(UserError, "partner_a"),
                self.env.cr.savepoint(),
            ):
                order.open2generated() if confirmed else order.draft2open()
            order.action_cancel()

    def test_bank_account_of_somebody_else(self):
        """Moved to another partner after the order was confirmed"""
        order = self.order(self.book("in_invoice", 100.0))
        order.draft2open()
        self.account.sudo().partner_id = self.partner_a
        with self.assertRaisesRegex(UserError, "partner_a"):
            order.open2generated()

    def test_same_vendor(self):
        """A bill of a contact, and another account of the vendor chosen by hand"""
        contact = self.partner_b.sudo().create(
            {"name": "Invoices", "type": "invoice", "parent_id": self.partner_b.id}
        )
        second = self.account.sudo().copy(
            {"acc_number": "NL02ABNA0123456789", "allow_out_payment": True}
        )
        bill = self.book("in_invoice", 100.0, partner_id=contact.id)
        order = self.order(bill)
        order.payment_line_ids.partner_bank_id = second
        order.draft2open()
        second.partner_id = contact
        order.open2generated()
        self.assertEqual(order.state, "generated")

    def test_partly_paid(self):
        bill = self.book("in_invoice", 100.0)
        refund = bill._reverse_moves(
            [{"invoice_date": self.today, "date": self.today, "ref": "CREDIT"}]
        )
        refund.invoice_line_ids.price_unit = 30.0
        refund.action_post()
        (bill + refund).line_ids.filtered(
            lambda line: line.display_type == "payment_term"
        ).reconcile()
        self.assertEqual(bill.payment_state, "partial")
        order = self.order(bill)
        self.assertEqual(order.payment_line_ids.amount_currency, 70.0)
        order.payment_line_ids.amount_currency = 100.0
        with (
            self.assertRaisesRegex(UserError, "less left to pay"),
            self.env.cr.savepoint(),
        ):
            order.draft2open()
        order.payment_line_ids.amount_currency = 70.0
        order.draft2open()
        order.open2generated()
        order.generated2uploaded()
        self.assertEqual(bill.payment_state, "in_payment")

    # Customers -----------------------------------------------------------------

    def reminded(self):
        run = self.env["credit.control.run"].create({"date": self.today})
        run.generate_credit_lines()
        return run, run.line_ids.move_line_id.move_id

    def test_no_follow_up_on_the_invoice(self):
        quiet, late = self.book("out_invoice", 100.0), self.book("out_invoice", 50.0)
        quiet.no_followup = True
        self.assertEqual(self.reminded()[1], late)

    def test_invoice_back_in_draft(self):
        """Between approving and sending"""
        invoice = self.book("out_invoice", 100.0)
        run, _moves = self.reminded()
        run.set_to_ready_lines()
        invoice.button_draft()
        run.run_channel_action()
        self.assertEqual(run.line_ids.state, "ignored")

    def test_customer_followed_up_by_hand(self):
        self.book("out_invoice", 100.0)
        self.partner_a.sudo().manual_followup = True
        self.assertFalse(self.reminded()[1])

    def test_contact_of_a_customer_followed_up_by_hand(self):
        contact = (
            self.env["res.partner"]
            .sudo()
            .create(
                {"name": "Invoices", "type": "invoice", "parent_id": self.partner_a.id}
            )
        )
        self.partner_a.sudo().manual_followup = True
        invoice = self.book("out_invoice", 100.0)
        invoice.sudo().line_ids.partner_id = contact
        self.assertFalse(self.reminded()[1])

    def test_customer_who_paid(self):
        paid, late = self.book("out_invoice", 100.0), self.book("out_invoice", 50.0)
        self.pay(paid)
        self.assertEqual(paid.payment_state, "in_payment")
        self.assertEqual(self.reminded()[1], late)

    def test_paid_between_approving_and_sending(self):
        paid, late = self.book("out_invoice", 100.0), self.book("out_invoice", 50.0)
        run, moves = self.reminded()
        self.assertEqual(moves, paid + late)
        run.set_to_ready_lines()
        self.pay(paid)
        run.run_channel_action()
        state = {line.invoice_id: line.state for line in run.line_ids}
        self.assertEqual(state[paid], "ignored")
        self.assertIn(state[late], ("queued", "sent"))
        self.assertEqual(run.line_ids.communication_id.total_due, 50.0)

    def arrives(self, amount, moves, **vals):
        """A line of the bank, matched with the invoices."""
        line = self.env["account.bank.statement.line"].create(
            {
                "journal_id": self.bank.id,
                "date": self.today,
                "payment_ref": "From the customer",
                "partner_id": self.partner_a.id,
                "amount": amount,
                **vals,
            }
        )
        items = moves.line_ids.filtered(
            lambda ln: ln.account_id.account_type == "asset_receivable"
        )
        _liquidity, suspense, _other = line._seek_for_lines()
        suspense.account_id = items.account_id
        (suspense + items).reconcile()
        return line

    def due(self, run):
        return {line.invoice_id: line.balance_due for line in run.line_ids}

    def test_part_arrives_between_approving_and_sending(self):
        """The mail and the letter ask for the rest."""
        invoice = self.book("out_invoice", 100.0)
        run, _moves = self.reminded()
        run.set_to_ready_lines()
        self.arrives(40.0, invoice)
        run.run_channel_action()
        self.assertEqual(self.due(run), {invoice: 60.0})
        communication = run.line_ids.communication_id
        self.assertEqual(communication.total_invoiced, 100.0)
        self.assertEqual(communication.total_due, 60.0)
        self.assertIn("60.00", communication._get_credit_control_communication_table())

    def test_less_arrives_than_was_registered(self):
        invoice = self.book("out_invoice", 100.0)
        self.pay(invoice)
        run, moves = self.reminded()
        self.assertFalse(moves)
        self.assertIn("passed over", run.report)
        self.assertIn(": 1.", run.report)
        self.arrives(60.0, invoice)
        self.assertEqual(invoice.payment_state, "in_payment")
        run, moves = self.reminded()
        self.assertEqual(self.due(run), {invoice: 40.0})
        self.assertNotIn("passed over", run.report)

    def test_part_was_registered(self):
        invoice = self.book("out_invoice", 100.0)
        self.pay(invoice, amount=30.0)
        self.assertEqual(self.due(self.reminded()[0]), {invoice: 70.0})

    def test_one_payment_for_two_invoices(self):
        first, second = self.book("out_invoice", 100.0), self.book("out_invoice", 50.0)
        payment = self.pay(first + second, group_payment=True)
        self.assertEqual(payment.amount, 150.0)
        self.assertFalse(self.reminded()[1])
        self.arrives(120.0, first + second)
        run, _moves = self.reminded()
        self.assertEqual(sum((first + second).mapped("amount_residual")), 30.0)
        self.assertEqual(sum(self.due(run).values()), 30.0)

    def test_a_match_that_is_undone(self):
        """The payment is on its way again, for all of the invoice: the run says so. What
        is then matched for less leaves the rest to remind of."""
        invoice = self.book("out_invoice", 100.0)
        payment = self.pay(invoice)
        line = self.arrives(100.0, invoice)
        self.assertEqual((invoice.payment_state, payment.state), ("paid", "paid"))
        line.move_id.line_ids.remove_move_reconcile()
        self.assertEqual(invoice.payment_state, "in_payment")
        run, moves = self.reminded()
        self.assertFalse(moves)
        self.assertIn(": 1.", run.report)
        self.arrives(60.0, invoice)
        self.assertEqual(self.due(self.reminded()[0]), {invoice: 40.0})

    def test_registered_after_a_part_arrived(self):
        """The second payment is another one than the bank line."""
        invoice = self.book("out_invoice", 100.0)
        self.arrives(60.0, invoice)
        payment = self.pay(invoice)
        self.assertEqual(payment.amount, 40.0)
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE account_payment SET create_date = create_date + interval '1 hour' "
            "WHERE id = %s",
            [payment.id],
        )
        self.env.invalidate_all()
        self.assertFalse(self.reminded()[1])

    def passed_over(self, count=1):
        run, moves = self.reminded()
        self.assertFalse(moves, self.due(run))
        self.assertIn(f": {count}.", run.report)

    def test_one_of_two_payments_arrived(self):
        for amounts, bank in (((60.0, 40.0), 40.0), ((40.0, 60.0), 40.0)):
            with self.subTest(amounts):
                invoice = self.book("out_invoice", 100.0)
                payments = [self.pay(invoice, amount=a) for a in amounts]
                self.arrives(bank, invoice)
                self.assertEqual(
                    {p.amount: p.state for p in payments},
                    {60.0: "in_process", 40.0: "paid"},
                )
                self.passed_over()
                self.arrives(60.0, invoice)

    def test_one_of_two_equal_payments_arrived(self):
        invoice = self.book("out_invoice", 100.0)
        for _nr in range(2):
            self.pay(invoice, amount=50.0)
        self.arrives(50.0, invoice)
        self.passed_over()

    def test_one_payment_arrived_and_the_other_for_less(self):
        invoice = self.book("out_invoice", 100.0)
        for amount in (60.0, 40.0):
            self.pay(invoice, amount=amount)
        self.arrives(40.0, invoice)
        self.arrives(35.0, invoice)
        self.assertEqual(self.due(self.reminded()[0]), {invoice: 25.0})

    def test_nobody_can_tell_which_payment_arrived(self):
        """50 is neither 60 nor 40."""
        invoice = self.book("out_invoice", 100.0)
        for amount in (60.0, 40.0):
            self.pay(invoice, amount=amount)
        self.arrives(50.0, invoice)
        self.passed_over()

    def test_one_payment_in_two_lines(self):
        """150 registered for two invoices comes in as 100 and 50, a third one waits."""
        first, second = self.book("out_invoice", 100.0), self.book("out_invoice", 80.0)
        self.pay(second, amount=30.0)
        self.pay(first + second, group_payment=True, amount=150.0)
        self.arrives(100.0, first)
        self.arrives(50.0, second)
        self.passed_over()

    def test_one_of_two_payments_in_dollars(self):
        """The rate changed between the invoice and the payment."""
        usd = self.env.ref("base.USD").sudo()
        usd.active = True
        day = self.today - relativedelta(days=15)
        for at, rate in ((day, 1.1), (self.today, 1.3)):
            self.env["res.currency.rate"].sudo().create(
                {
                    "currency_id": usd.id,
                    "company_id": self.company.id,
                    "name": at,
                    "rate": rate,
                }
            )
        invoice = self.book("out_invoice", 100.0, currency_id=usd.id)
        for amount in (60.0, 40.0):
            self.pay(invoice, amount=amount, currency_id=usd.id)
        self.arrives(30.77, invoice, foreign_currency_id=usd.id, amount_currency=40.0)
        self.assertEqual(invoice.amount_residual, 60.0)
        self.passed_over()

    # A credit note paid along ---------------------------------------------------

    def test_credit_note_paid_along(self):
        invoice, credit = self.book("out_invoice", 100.0), self.book("out_refund", 30.0)
        payment = self.pay(invoice + credit, group_payment=True)
        self.assertEqual(payment.amount, 70.0)
        self.passed_over()
        # matched with the invoice only: the credit note is open, and so are 30
        self.arrives(70.0, invoice)
        self.assertEqual(invoice.amount_residual, 30.0)
        self.passed_over()

    def test_credit_note_paid_along_and_less_arrives(self):
        invoice, credit = self.book("out_invoice", 100.0), self.book("out_refund", 30.0)
        self.pay(invoice + credit, group_payment=True)
        self.arrives(50.0, invoice)
        self.assertEqual(self.due(self.reminded()[0]), {invoice: 20.0})

    def test_credit_note_paid_along_with_two_invoices(self):
        first, second = self.book("out_invoice", 100.0), self.book("out_invoice", 50.0)
        credit = self.book("out_refund", 30.0)
        payment = self.pay(first + second + credit, group_payment=True)
        self.assertEqual(payment.amount, 120.0)
        self.passed_over(2)

    def test_credit_note_that_was_not_paid_along(self):
        """It is not known what it is for: the reminder is for the invoice."""
        invoice = self.book("out_invoice", 100.0)
        self.book("out_refund", 30.0)
        self.pay(invoice, amount=70.0)
        self.assertEqual(self.due(self.reminded()[0]), {invoice: 30.0})

    def test_opening_balance(self):
        """A journal entry has No Follow-Up on it until the bookkeeper takes it off."""
        receivable = self.partner_a.property_account_receivable_id
        day = self.today - relativedelta(days=15)
        entry = self.env["account.move"].create(
            {
                "journal_id": self.company_data["default_journal_misc"].id,
                "date": day,
                "line_ids": [
                    Command.create(
                        {
                            "account_id": receivable.id,
                            "partner_id": self.partner_a.id,
                            "date_maturity": day,
                            "debit": 100.0,
                        }
                    ),
                    Command.create(
                        {
                            "account_id": self.company_data[
                                "default_account_revenue"
                            ].id,
                            "credit": 100.0,
                        }
                    ),
                ],
            }
        )
        entry.action_post()
        self.assertFalse(self.reminded()[1])
        item = entry.line_ids.filtered("debit")
        item.no_followup = False
        self.assertEqual(self.reminded()[1], entry)
        view = self.env["account.move.line"].get_view(
            self.env.ref("account.view_move_line_tree").id
        )
        self.assertIn('name="no_followup"', view["arch"])
