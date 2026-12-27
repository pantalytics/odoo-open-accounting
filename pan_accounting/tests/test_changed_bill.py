# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""A bill on a payment order changes before the file is made. The order says so, refuses,
and pays what is open now after one button. The amounts here are counted from the journal
items, and read from the file for the bank."""

import base64
from decimal import Decimal

from dateutil.relativedelta import relativedelta
from lxml import etree

from odoo import Command, fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import new_test_user, tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


@tagged("post_install", "-at_install")
class TestChangedBill(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        cls.eur = cls.env.ref("base.EUR")
        cls.eur.active = True
        cls.company.currency_id = cls.eur
        cls.usd = cls.env.ref("base.USD")
        cls.usd.active = True
        cls.usd.rate_ids.unlink()
        cls.env["res.currency.rate"].create(
            {
                "currency_id": cls.usd.id,
                "company_id": cls.company.id,
                "name": "2020-01-01",
                "rate": 1.25,
            }
        )
        Bank = cls.env["res.partner.bank"]
        accounts = Bank.create(
            [
                {
                    "acc_number": number,
                    "partner_id": partner.id,
                    "allow_out_payment": True,
                }
                for number, partner in (
                    ("NL91ABNA0417164300", cls.company.partner_id),
                    ("NL20INGB0001234567", cls.partner_b),
                    ("NL02ABNA0123456789", cls.partner_b),
                    ("NL39RABO0300065264", cls.partner_a),
                )
            ]
        )
        cls.first, cls.second = accounts[1], accounts[2]
        cls.company_data["default_journal_bank"].bank_account_id = accounts[0]
        cls.today = fields.Date.context_today(cls.company)
        user = new_test_user(
            cls.env,
            login="pan_changed_bill",
            groups="base.group_user,account.group_account_user",
            company_id=cls.company.id,
            company_ids=[Command.set(cls.company.ids)],
        )
        cls.env = cls.env(
            user=user, context={"allowed_company_ids": cls.company.ids, "lang": "en_US"}
        )

    def book(self, amount, ref="BILL", move_type="in_invoice", **vals):
        move = self.env["account.move"].create(
            {
                "move_type": move_type,
                "partner_id": self.partner_b.id,
                "invoice_date": self.today,
                "invoice_payment_term_id": False,
                "invoice_date_due": self.today,
                "ref": ref,
                "partner_bank_id": self.first.id,
                "invoice_line_ids": [
                    Command.create({"name": "A", "price_unit": amount, "tax_ids": []})
                ],
                **vals,
            }
        )
        move.action_post()
        return move

    def order(self, bills):
        return self.env["account.payment.order"].browse(
            bills.create_account_payment_line()["res_id"]
        )

    def change(self, bill, amount=None, **vals):
        bill.button_draft()
        if vals:
            bill.write(vals)
        if amount is not None:
            bill.invoice_line_ids.price_unit = amount
        bill.action_post()
        self.env.invalidate_all()

    def open_now(self, bill):
        """From the ledger: what the bill owes, less what is matched with it"""
        self.env.flush_all()
        self.env.cr.execute(
            """
            SELECT -SUM(item.amount_currency
                    - COALESCE((SELECT SUM(debit_amount_currency)
                        FROM account_partial_reconcile WHERE debit_move_id = item.id), 0)
                    + COALESCE((SELECT SUM(credit_amount_currency)
                        FROM account_partial_reconcile WHERE credit_move_id = item.id), 0))
              FROM account_move_line item
              JOIN account_account account ON account.id = item.account_id
             WHERE item.move_id = %s AND account.account_type = 'liability_payable'
            """,
            [bill.id],
        )
        return Decimal(str(self.env.cr.fetchone()[0])).quantize(Decimal("0.01"))

    def in_file(self, order):
        """[(account, currency, amount)] as the bank reads it"""
        xml = etree.fromstring(base64.b64decode(order.payment_file_id.datas))
        return sorted(
            (
                node.findtext(".//{*}CdtrAcct//{*}IBAN"),
                node.find(".//{*}InstdAmt").get("Ccy"),
                Decimal(node.findtext(".//{*}InstdAmt")),
            )
            for node in xml.iterfind(".//{*}CdtTrfTxInf")
        )

    def refused(self, order, *texts):
        self.assertTrue(order.bill_changes)
        step = order.open2generated if order.state == "open" else order.draft2open
        state = order.state
        with self.assertRaises(UserError) as error, self.env.cr.savepoint():
            step()
        said = "".join(str(error.exception).split())
        for text in (*texts, "Take Open Amounts"):
            self.assertIn("".join(text.split()), said)
        self.assertEqual(order.state, state)
        self.assertFalse(order.payment_file_id)

    def pay(self, order):
        self.env.invalidate_all()
        self.assertFalse(order.bill_changes)
        order.draft2open()
        order.open2generated()
        return self.in_file(order)

    def test_another_amount(self):
        """Up and down, before and after the order was confirmed"""
        for new in (500.0, 40.0):
            for confirmed in (False, True):
                with self.subTest(new=new, confirmed=confirmed):
                    bill = self.book(100.0, f"BILL {new} {confirmed}")
                    order = self.order(bill)
                    self.assertFalse(order.bill_changes)
                    if confirmed:
                        order.draft2open()
                    self.change(bill, new)
                    self.refused(order, bill.name, "100.00 €", f"{new:.2f} €")
                    self.assertTrue(order.payment_line_ids.bill_changed)
                    order.action_take_open_amounts()
                    self.assertEqual(
                        order.state, "draft", "the new amount is confirmed"
                    )
                    self.assertFalse(order.payment_ids)
                    self.assertIn(bill.name, order.message_ids[0].body)
                    self.assertEqual(self.open_now(bill), Decimal(str(new)))
                    self.assertEqual(
                        self.pay(order),
                        [("NL20INGB0001234567", "EUR", self.open_now(bill))],
                    )
                    order.generated2uploaded()
                    self.env.invalidate_all()
                    self.assertFalse(order.payment_line_ids.bill_changed)
                    self.assertIn(bill.payment_state, ("in_payment", "paid"))

    def test_same_amount_again(self):
        """Back to draft and posted as it was: nothing to say"""
        bill = self.book(100.0)
        order = self.order(bill)
        self.change(bill, 100.0, ref="Better number")
        self.assertEqual(self.pay(order), [("NL20INGB0001234567", "EUR", Decimal(100))])

    def test_part_payment(self):
        """Somebody lowered the line. That stays, until the bill changes."""
        bill, other = self.book(100.0), self.book(70.0, "OTHER")
        order = self.order(bill + other)
        lines = {line.move_line_id.move_id: line for line in order.payment_line_ids}
        lines[bill].amount_currency = 33.0
        self.env.invalidate_all()
        self.assertFalse(order.bill_changes)
        self.change(other, 80.0)
        self.assertNotIn(bill.name, order.bill_changes)
        order.action_take_open_amounts()
        self.assertEqual(lines[bill].amount_currency, 33.0)
        self.assertEqual(lines[other].amount_currency, 80.0)
        self.assertEqual(
            self.pay(order), [("NL20INGB0001234567", "EUR", Decimal("113.00"))]
        )
        order.generated2uploaded()
        order.action_cancel()
        order.cancel2draft()
        self.change(bill, 500.0)
        self.refused(order, bill.name, "100.00 €", "500.00 €", "33.00 €")
        # who types a part now, has seen the 500
        lines[bill].amount_currency = 44.0
        self.assertEqual(
            self.pay(order), [("NL20INGB0001234567", "EUR", Decimal("124.00"))]
        )

    def test_part_payment_of_a_bill_that_changed(self):
        bill = self.book(100.0)
        order = self.order(bill)
        order.payment_line_ids.amount_currency = 33.0
        order.draft2open()
        self.change(bill, 500.0)
        self.refused(order, "33.00 €")
        order.action_take_open_amounts()
        self.assertEqual(order.payment_line_ids.amount_currency, 500.0)

    def test_another_bank_account(self):
        for confirmed in (False, True):
            with self.subTest(confirmed=confirmed):
                bill = self.book(100.0, f"BILL {confirmed}")
                order = self.order(bill)
                if confirmed:
                    order.draft2open()
                self.change(bill, partner_bank_id=self.second.id)
                self.refused(
                    order, bill.name, "NL20INGB0001234567", "NL02ABNA0123456789"
                )
                order.action_take_open_amounts()
                self.assertEqual(
                    self.pay(order), [("NL02ABNA0123456789", "EUR", Decimal(100))]
                )

    def test_bank_account_chosen_on_the_line(self):
        """Stays with a new amount, not with a new account on the bill"""
        third = self.first.sudo().copy(
            {"acc_number": "BE68539007547034", "allow_out_payment": True}
        )
        bill = self.book(100.0)
        order = self.order(bill)
        line = order.payment_line_ids
        line.partner_bank_id = third
        self.env.invalidate_all()
        self.assertFalse(order.bill_changes)
        self.change(bill, 120.0)
        order.action_take_open_amounts()
        self.assertEqual(line.partner_bank_id, third)
        self.assertEqual(line.amount_currency, 120.0)
        self.change(bill, partner_bank_id=self.second.id)
        self.refused(order, "BE68539007547034", "NL02ABNA0123456789")
        order.action_take_open_amounts()
        self.assertEqual(line.partner_bank_id, self.second)

    def test_another_due_date(self):
        """A draft order takes it by itself, a confirmed one has the old day"""
        later = self.today + relativedelta(days=20)
        latest = self.today + relativedelta(days=30)
        bill = self.book(100.0)
        order = self.order(bill)
        self.change(bill, invoice_date_due=later)
        self.assertFalse(order.bill_changes)
        order.draft2open()
        self.assertEqual(order.payment_line_ids.date, later)
        self.change(bill, invoice_date_due=latest)
        self.refused(order, bill.name)
        order.action_take_open_amounts()
        order.draft2open()
        self.assertEqual(order.payment_line_ids.date, latest)
        self.assertEqual(order.payment_ids.date, latest)
        order.open2generated()

    def test_paid_at_once_whatever_the_due_date(self):
        bill = self.book(100.0)
        order = self.order(bill)
        order.date_prefered = "now"
        order.draft2open()
        self.change(bill, invoice_date_due=self.today + relativedelta(days=20))
        self.assertFalse(order.bill_changes)
        order.open2generated()

    def test_foreign_currency(self):
        """The amounts are of the bill, whatever the rate does"""
        bill = self.book(100.0, currency_id=self.usd.id)
        order = self.order(bill)
        self.env["res.currency.rate"].sudo().create(
            {
                "currency_id": self.usd.id,
                "company_id": self.company.id,
                "name": self.today,
                "rate": 2.0,
            }
        )
        self.env.invalidate_all()
        self.assertFalse(order.bill_changes)
        self.change(bill, 250.0)
        self.refused(order, "$ 100.00", "$ 250.00")
        order.action_take_open_amounts()
        self.assertEqual(self.pay(order), [("NL20INGB0001234567", "USD", Decimal(250))])

    def test_from_dollars_to_euros(self):
        """The same number, and another amount"""
        bill = self.book(100.0, currency_id=self.usd.id)
        order = self.order(bill)
        self.change(bill, 100.0, currency_id=self.eur.id)
        self.refused(order, "$ 100.00", "100.00 €")
        order.action_take_open_amounts()
        self.assertEqual(self.pay(order), [("NL20INGB0001234567", "EUR", Decimal(100))])

    def match(self, *moves):
        self.env["account.move.line"].union(
            *(
                move.line_ids.filtered(lambda ln: ln.display_type == "payment_term")
                for move in moves
            )
        ).reconcile()
        self.env.invalidate_all()

    def test_credit_note_matched_with_the_bill(self):
        bill = self.book(100.0)
        order = self.order(bill)
        refund = self.book(30.0, "CREDIT", "in_refund")
        self.match(bill, refund)
        self.refused(order, "100.00 €", "70.00 €")
        order.action_take_open_amounts()
        self.assertEqual(self.open_now(bill), Decimal(70))
        self.assertEqual(self.pay(order), [("NL20INGB0001234567", "EUR", Decimal(70))])

    def test_credit_note_on_the_order_changes(self):
        bill = self.book(100.0)
        refund = self.book(30.0, "CREDIT", "in_refund")
        order = self.order(bill + refund)
        self.assertEqual(order.total_company_currency, 70.0)
        self.change(refund, 45.5)
        self.refused(order, refund.name)
        order.action_take_open_amounts()
        self.assertEqual(
            self.pay(order),
            [
                (
                    "NL20INGB0001234567",
                    "EUR",
                    self.open_now(bill) + self.open_now(refund),
                )
            ],
        )
        self.assertEqual(self.in_file(order)[0][2], Decimal("54.50"))

    def test_credit_note_on_the_order_matched_with_the_bill(self):
        """Nothing is left of it: off the order, or it would be taken off twice"""
        bill = self.book(100.0)
        refund = self.book(30.0, "CREDIT", "in_refund")
        order = self.order(bill + refund)
        self.match(bill, refund)
        order.action_take_open_amounts()
        self.assertEqual(order.payment_line_ids.move_line_id.move_id, bill)
        self.assertEqual(self.pay(order), [("NL20INGB0001234567", "EUR", Decimal(70))])

    def test_cash_discount(self):
        """2% within ten days. The line was lowered for it, the bill goes up."""
        term = (
            self.env["account.payment.term"]
            .sudo()
            .create(
                {
                    "name": "2/10",
                    "company_id": self.company.id,
                    "early_discount": True,
                    "discount_percentage": 2,
                    "discount_days": 10,
                    "line_ids": [
                        Command.create(
                            {"value": "percent", "value_amount": 100, "nb_days": 30}
                        )
                    ],
                }
            )
        )
        bill = self.book(100.0, invoice_payment_term_id=term.id)
        order = self.order(bill)
        order.payment_line_ids.amount_currency = 98.0
        order.date_prefered = "now"
        order.draft2open()
        self.assertFalse(order.bill_changes)
        self.change(bill, 200.0)
        self.refused(order, "98.00 €", "200.00 €")
        order.action_take_open_amounts()
        order.payment_line_ids.amount_currency = 196.0
        self.assertEqual(self.pay(order), [("NL20INGB0001234567", "EUR", Decimal(196))])

    def test_instalments(self):
        """Each part of the bill is a line of its own"""
        term = (
            self.env["account.payment.term"]
            .sudo()
            .create(
                {
                    "name": "30/70",
                    "company_id": self.company.id,
                    "line_ids": [
                        Command.create(
                            {"value": "percent", "value_amount": part, "nb_days": days}
                        )
                        for part, days in ((30, 0), (70, 30))
                    ],
                }
            )
        )
        bill = self.book(100.0, invoice_payment_term_id=term.id)
        order = self.order(bill)
        self.assertEqual(len(order.payment_line_ids), 2)
        self.change(bill, 200.0)
        self.refused(order, "30.00 €", "60.00 €", "70.00 €", "140.00 €")
        order.action_take_open_amounts()
        self.assertEqual(
            sorted(line[2] for line in self.pay(order)), [Decimal(60), Decimal(140)]
        )
        order.action_cancel()
        bill.button_draft()
        with self.assertRaisesRegex(UserError, order.name), self.env.cr.savepoint():
            bill.invoice_payment_term_id = False
            self.env.flush_all()

    def test_other_vendor_is_not_paid_by_the_button(self):
        bill = self.book(100.0)
        order = self.order(bill)
        self.change(
            bill,
            500.0,
            partner_id=self.partner_a.id,
            partner_bank_id=self.partner_a.bank_ids[:1].id,
        )
        order.action_take_open_amounts()
        self.assertEqual(order.payment_line_ids.amount_currency, 100.0)
        with self.assertRaisesRegex(UserError, "partner_a"):
            order.draft2open()

    def test_after_the_file(self):
        """The order says so. It is with the bank: cancel it to change it."""
        bill = self.book(100.0)
        order = self.order(bill)
        order.draft2open()
        order.open2generated()
        self.change(bill, 500.0)
        self.assertIn(bill.name, order.bill_changes)
        with self.assertRaises(UserError):
            order.action_take_open_amounts()

    def test_order_somebody_else_put_back(self):
        """Two people: one takes the open amounts, the other makes the file"""
        bill = self.book(100.0)
        order = self.order(bill)
        order.draft2open()
        self.change(bill, 500.0)
        order.action_take_open_amounts()
        with self.assertRaisesRegex(UserError, "in status Draft already"):
            order.open2generated()

    def test_line_from_before_the_upgrade(self):
        """Nobody knows whether 33 of 100 was meant, so the order asks"""
        bill = self.book(100.0)
        order = self.order(bill)
        line = order.payment_line_ids
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE account_payment_line SET bill_currency_id = NULL, bill_open_amount = "
            "NULL, bill_bank_id = NULL, bill_date_due = NULL WHERE id = %s",
            line.ids,
        )
        self.env.invalidate_all()
        self.assertFalse(order.bill_changes)
        self.env.cr.execute(
            "UPDATE account_payment_line SET amount_currency = 33 WHERE id = %s",
            line.ids,
        )
        self.env.invalidate_all()
        self.refused(order, "100.00 €", "33.00 €")
        line.amount_currency = 34.0
        self.assertEqual(self.pay(order), [("NL20INGB0001234567", "EUR", Decimal(34))])

    def test_debit_order(self):
        """What is collected from a customer goes the same way"""
        line = self.env["account.payment.line"].new(
            {
                "order_id": self.env["account.payment.order"].new(
                    {"payment_type": "inbound", "company_id": self.company.id}
                ),
                "move_line_id": self.book(80.0, "OUT", "out_invoice")
                .line_ids.filtered(lambda ln: ln.display_type == "payment_term")
                .id,
            }
        )
        self.assertEqual(line.bill_open_amount, 80.0)

    def test_who_may(self):
        bill = self.book(100.0)
        order = self.order(bill)
        order.draft2open()
        self.change(bill, 500.0)
        for role in ("readonly", "invoice"):
            user = new_test_user(
                self.env(su=True),
                login=f"pan_changed_{role}",
                groups=f"base.group_user,account.group_account_{role}",
                company_id=self.company.id,
                company_ids=[Command.set(self.company.ids)],
            )
            with self.assertRaises(AccessError), self.env.cr.savepoint():
                order.with_user(user).action_take_open_amounts()
        self.assertEqual(order.payment_line_ids.amount_currency, 100.0)

    # Invoicing only --------------------------------------------------------------

    def test_add_to_payment_order_is_for_bookkeepers(self):
        user = new_test_user(
            self.env(su=True),
            login="pan_only_invoices",
            groups="base.group_user,account.group_account_invoice",
            company_id=self.company.id,
            company_ids=[Command.set(self.company.ids)],
        )
        bill = self.book(100.0).with_user(user)
        bill.check_access("write")
        for env, shown in ((self.env, 1), (self.env(user=user), 0)):
            for view in ("account.view_move_form", "account.view_in_invoice_tree"):
                kind = "form" if "form" in view else "list"
                arch = env["account.move"].get_view(env.ref(view).id, kind)["arch"]
                self.assertEqual(
                    "create_account_payment_line" in arch, bool(shown), view
                )
        method = bill.preferred_payment_method_line_id
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            bill.create_account_payment_line()
        self.env.invalidate_all()
        self.assertEqual(bill.preferred_payment_method_line_id, method)
        self.assertFalse(bill.sudo().line_ids.payment_line_ids)
        # and may still correct a bill that is on an order
        self.order(bill.with_env(self.env))
        self.change(bill, 120.0)
        self.assertEqual(bill.state, "posted")
