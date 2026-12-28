# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""The bank takes a collection back."""

import base64
from datetime import timedelta
from decimal import Decimal

from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import new_test_user, tagged

from odoo.addons.pan_accounting.tests.test_camt import camt, entry, statement

from .common import OURS, DirectDebitCommon


def returned(ref=None, code="AM04", amount=None, charges=None, text=""):
    out = f"<Refs><EndToEndId>{ref}</EndToEndId></Refs>" if ref else ""
    if amount is not None:
        out += f'<AmtDtls><TxAmt><Amt Ccy="EUR">{amount}</Amt></TxAmt></AmtDtls>'
    if charges is not None:
        out += f'<Chrgs><Amt Ccy="EUR">{charges}</Amt></Chrgs>'
    if text:
        out += f"<RmtInf><Ustrd>{text}</Ustrd></RmtInf>"
    if code:
        out += f"<RtrInf><Rsn><Cd>{code}</Cd></Rsn></RtrInf>"
    return f"<TxDtls>{out}</TxDtls>"


@tagged("post_install", "-at_install")
class TestReturns(DirectDebitCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.mandates = cls.env["account.banking.mandate"].concat(
            *(cls.mandate(customer, pan_collected=True) for customer in cls.customers)
        )
        cls.fees = cls.bank._pan_fee_account() or cls.company_data[
            "default_account_expense"
        ].copy({"code": "659999", "name": "Bank Fees"})
        cls.bank.default_expense_account_id = cls.fees
        cls.way = cls.method.payment_account_id or cls.method._pan_outstanding_account()

    def by_hand(self, payment, code="AM04", user=None, **vals):
        wizard = (
            self.env["pan.collection.return"]
            .with_user(user or self.env.user)
            .create(
                {
                    "payment_id": payment.id,
                    "reason_id": self.reason(code).id,
                    **vals,
                }
            )
        )
        wizard.action_register()
        return payment.pan_return_id

    def reason(self, code):
        return self.env["payment.return.reason"].search([("code", "=", code)])

    def load(self, *entries, start=0):
        end = start + sum(amount for amount, _xml in entries)
        data = camt(
            statement(OURS, "A", start, end, *(xml for _amount, xml in entries))
        )
        wizard = (
            self.env["account.statement.import"]
            .with_user(self.bookkeeper)
            .with_context(_test_account_reconcile_oca=True)
            .create(
                {
                    "statement_file": base64.b64encode(data.encode()),
                    "statement_filename": "statement.xml",
                }
            )
        )
        result = wizard._import_file()
        lines = self.env["account.bank.statement"].browse(result["statement_ids"])
        return lines.line_ids.with_user(self.env.user).sorted("amount")

    def one(self, amount, *details):
        return amount, entry(amount, *details, day=self.today.isoformat())

    # By hand ---------------------------------------------------------------------------

    def test_by_hand(self):
        """The invoice is open again, and what the bank did is on the right accounts"""
        invoice, other = (
            self.invoice(100, days=-10),
            self.invoice(60, self.customers[1]),
        )
        order = self.collect(invoice | other)
        self.assertTrue(self.bank_line(160, order.payment_lot_ids.name).is_reconciled)
        payment = order.payment_ids.filtered(lambda p: p.amount == 100)
        self.assertFalse(self.reminded())
        line = self.bank_line(-102.50, "STORNO", self.today)
        self.assertFalse(line.is_reconciled)
        returned = self.by_hand(payment, fee=2.5)
        self.assertTrue(line.is_reconciled, "the bank line of the amount is proposed")
        self.assertEqual(returned.date, line.date)
        self.assertEqual(invoice.amount_residual, 100)
        self.assertEqual(invoice.payment_state, "not_paid")
        self.assertTrue(invoice.returned_payment)
        self.assertEqual(other.payment_state, "paid")
        self.assertEqual(payment.state, "paid", "it came in, and went back")
        self.assertEqual(self.balance(self.way), Decimal("0.00"))
        self.assertEqual(self.balance(self.fees), Decimal("2.50"))
        self.assertEqual(self.balance(self.bank.default_account_id), Decimal("57.50"))
        self.assertIn("Not enough money", invoice.message_ids[0].body)
        self.assertEqual(self.reminded(), invoice)
        self.assertEqual(self.mandates[0].state, "valid")

    def test_mandate_of_each_reason(self):
        for code, state in (
            ("AC01", "cancel"),
            ("AC04", "cancel"),
            ("MD01", "cancel"),
            ("MD07", "cancel"),
            ("AM04", "valid"),
            ("MD06", "valid"),
            ("MS02", "valid"),
            ("MS03", "valid"),
        ):
            mandate = self.customers[2].valid_mandate_id
            order = self.collect(self.invoice(10, self.customers[2]))
            self.by_hand(order.payment_ids, code)
            self.assertEqual((code, mandate.state), (code, state))
            if state == "cancel":
                self.assertIn(code, mandate.pan_reason)
                self.mandate(self.customers[2])

    def test_collect_again(self):
        invoice = self.invoice(100)
        first = self.collect(invoice)
        self.by_hand(first.payment_ids)
        second = self.collect(invoice)
        self.assertEqual(invoice.amount_residual, 0)
        self.assertEqual(second.payment_ids.amount, 100)
        self.assertNotEqual(first.payment_ids.memo, second.payment_ids.memo)
        with self.assertRaisesRegex(UserError, "again since"):
            first.payment_ids.pan_return_id.action_cancel()

    def test_one_off_can_be_used_again(self):
        """The one collection it was for did not happen"""
        self.mandates[0].cancel()
        mandate = self.mandate(type="oneoff")
        invoice = self.invoice(100)
        self.assertEqual(invoice.mandate_id, mandate)
        order = self.collect(invoice)
        self.assertEqual(mandate.state, "expired")
        self.by_hand(order.payment_ids)
        self.assertEqual(mandate.state, "valid")
        order = self.collect(invoice)
        self.assertEqual(order.payment_lot_ids.sequence_type, "OOFF")

    def test_with_a_credit_note(self):
        """What the customer owes is open again, and the credit note stays taken off"""
        invoice = self.invoice(100)
        credit = self.invoice(30, move_type="out_refund")
        order = self.collect(invoice | credit)
        self.assertEqual(order.payment_ids.amount, 70)
        self.by_hand(order.payment_ids)
        self.assertEqual(invoice.amount_residual - credit.amount_residual, 70)
        self.assertEqual(sum(self.collect(invoice).payment_ids.mapped("amount")), 70)

    def test_cancel_a_return(self):
        invoice = self.invoice(100)
        order = self.collect(invoice)
        payment = order.payment_ids
        returned = self.by_hand(payment, fee=1)
        with self.assertRaisesRegex(UserError, "Cancel those returns first"):
            order.action_cancel()
        with self.assertRaisesRegex(UserError, "Cancel the return first"):
            payment.action_draft()
        returned.action_cancel()
        self.assertFalse(payment.pan_return_id)
        self.assertEqual(invoice.amount_residual, 0)
        self.assertEqual(self.balance(self.way), Decimal("100.00"))
        self.assertEqual(self.balance(self.fees), Decimal("0.00"))
        line = self.bank_line(-100, "x")
        returned = self.by_hand(payment, bank_line_id=line.id)
        with self.assertRaisesRegex(UserError, "Undo that first"):
            returned.action_cancel()

    def test_empty_return_is_refused(self):
        returned = self.env["payment.return"].create(
            {"journal_id": self.bank.id, "date": self.today}
        )
        with self.assertRaisesRegex(UserError, "Add the collections"):
            returned.action_confirm()
        self.assertEqual((returned.state, returned.move_id.id), ("draft", False))

    def test_never_returned_twice(self):
        order = self.collect(self.invoice(100))
        self.by_hand(order.payment_ids)
        with self.assertRaisesRegex(UserError, "returned already"):
            self.by_hand(order.payment_ids)
        again = self.env["payment.return"].create(
            {"journal_id": self.bank.id, "date": self.today}
        )
        with self.assertRaises(UserError):
            again.line_ids = [
                Command.create(
                    {
                        "move_line_ids": order.payment_ids._pan_customer_items().ids,
                        "amount": 100,
                    }
                )
            ]
            again.action_confirm()

    def test_not_in_the_future(self):
        order = self.collect(self.invoice(100))
        with self.assertRaisesRegex(UserError, "future"):
            self.by_hand(order.payment_ids, date=self.today + timedelta(1))

    def test_not_before_it_was_sent(self):
        order = self.order(self.invoice(100))
        order.draft2open()
        with self.assertRaisesRegex(UserError, "was not sent"):
            self.by_hand(order.payment_ids)

    def test_the_screen_of_returns(self):
        """OCA's own way: a return with the reference of the bank"""
        order = self.collect(self.invoice(100) | self.invoice(50, self.customers[1]))
        returned = self.env["payment.return"].create(
            {
                "journal_id": self.bank.id,
                "date": self.today,
                "line_ids": [
                    Command.create(
                        {"reference": p.memo, "reason_id": self.reason(c).id}
                    )
                    for p, c in zip(order.payment_ids, ("MD01", "AM04"), strict=True)
                ],
            }
        )
        returned.button_match()
        self.assertEqual(returned.total_amount, 150)
        self.assertEqual(returned.line_ids.partner_id, self.customers[:2])
        returned.line_ids[0].amount -= 1
        with self.assertRaisesRegex(UserError, "as a whole"):
            returned.action_confirm()
        returned.line_ids[0].amount += 1
        returned.action_confirm()
        self.assertEqual(order.payment_ids.pan_return_id, returned)
        self.assertEqual(self.balance(self.way), Decimal("0.00"))
        states = order.payment_ids.payment_line_ids.mandate_id.mapped("state")
        self.assertEqual(sorted(states), ["cancel", "valid"])

    def test_locked_period(self):
        order = self.collect(self.invoice(100))
        day = self.today - timedelta(5)
        self.company.fiscalyear_lock_date = day
        returned = self.by_hand(order.payment_ids, date=day - timedelta(1))
        self.assertGreater(returned.move_id.date, day)

    def test_who(self):
        order = self.collect(self.invoice(100))
        reader = self.make_user("dd_reads", "account.group_account_readonly")
        with self.assertRaises(AccessError):
            self.by_hand(order.payment_ids, user=reader)
        self.assertTrue(self.by_hand(order.payment_ids, user=self.bookkeeper, fee=1))

    def test_payment_of_another_company(self):
        order = self.collect(self.invoice(100))
        other = self.setup_other_company(name="Other")["company"]
        stranger = new_test_user(
            self.env,
            "dd_stranger",
            "account.group_account_user",
            company_id=other.id,
            company_ids=[Command.set(other.ids)],
        )
        Return = self.env["pan.collection.return"].with_user(stranger)
        vals = {
            "payment_id": order.payment_ids.id,
            "reason_id": self.env["payment.return.reason"].search([], limit=1).id,
        }
        with self.assertRaises(AccessError):
            Return.create(vals)
        with self.assertRaises(AccessError):
            Return.onchange(vals, ["payment_id"], {"amount": {}, "partner_id": {}})

    # From the statement ----------------------------------------------------------------

    def test_from_the_statement(self):
        """The day's collections less one that came back, in one file"""
        amounts = [Decimal("100.10"), Decimal("200.20"), Decimal("50.05")]
        invoices = self.env["account.move"].concat(
            *(
                self.invoice(float(amount), customer)
                for amount, customer in zip(amounts, self.customers, strict=False)
            )
        )
        order = self.collect(invoices)
        lot = order.payment_lot_ids
        payments = {p.amount: p for p in order.payment_ids}
        batch = f"<Btch><PmtInfId>{lot.name}</PmtInfId><NbOfTxs>3</NbOfTxs></Btch>"
        lines = self.load(
            self.one(-100.10, returned(payments[100.10].memo, "AM04")),
            self.one(-202.95, returned(payments[200.20].memo, "MD01")),
            self.one(350.35, batch),
        )
        self.assertEqual(lines.mapped("is_reconciled"), [True] * 3)
        self.assertEqual(self.balance(self.way), Decimal("0.00"))
        self.assertEqual(self.balance(self.fees), Decimal("2.75"))
        self.assertEqual(
            invoices.mapped("payment_state"), ["not_paid", "not_paid", "paid"]
        )
        self.assertEqual(
            [m.state for m in self.mandates[:3]], ["valid", "cancel", "valid"]
        )
        self.assertEqual(
            sorted(order.payment_ids.pan_return_id.line_ids.reason_id.mapped("code")),
            ["AM04", "MD01"],
        )

    def test_a_batch_of_returns(self):
        """One entry of the bank with two returns in it, each with its amount"""
        order = self.collect(self.invoice(100) | self.invoice(50, self.customers[1]))
        by_amount = {p.amount: p for p in order.payment_ids}
        lines = self.load(
            self.one(
                -150,
                returned(by_amount[100].memo, "MS03", 100),
                returned(by_amount[50].memo, "AC04", 50),
            )
        )
        self.assertEqual(lines.mapped("amount"), [-100, -50])
        self.assertEqual(lines.mapped("is_reconciled"), [True] * 2)
        self.assertEqual(self.mandates[1].state, "cancel")

    def test_charges_of_the_bank(self):
        order = self.collect(self.invoice(100) | self.invoice(50, self.customers[1]))
        by_amount = {p.amount: p for p in order.payment_ids}
        lines = self.load(
            self.one(-130, returned(by_amount[100].memo, charges=30)),
            self.one(-90, returned(by_amount[50].memo)),
        )
        # 30 is a lot, but the bank says so. 40 it does not explain.
        self.assertEqual(lines.mapped("is_reconciled"), [True, False])
        self.assertEqual(self.balance(self.fees), Decimal("30.00"))
        self.assertFalse(by_amount[50].pan_return_id)

    def test_a_bank_that_only_writes_text(self):
        order = self.collect(self.invoice(100))
        memo = order.payment_ids.memo
        line = self.bank_line(-100, f"/RTRN/MD07/EREF/{memo}/NAME/X")
        self.assertTrue(line.is_reconciled)
        self.assertEqual(
            order.payment_ids.pan_return_id.line_ids.reason_id.code, "MD07"
        )

    def test_unknown_code(self):
        order = self.collect(self.invoice(100))
        lines = self.load(self.one(-100, returned(order.payment_ids.memo, "ZZ99")))
        self.assertTrue(lines.is_reconciled)
        line = order.payment_ids.pan_return_id.line_ids
        self.assertEqual(line.reason_additional_information, "ZZ99")

    def test_opening_a_bank_line_books_nothing(self):
        order = self.collect(self.invoice(100))
        line = self.env["account.bank.statement.line"].create(
            {
                "journal_id": self.bank.id,
                "date": self.today,
                "payment_ref": order.payment_ids.memo,
                "amount": -100,
            }
        )
        line._do_auto_reconcile_invoices()
        self.assertFalse(order.payment_ids.pan_return_id)

    def test_not_ours(self):
        """Money that goes out with another reference, and one of another company"""
        order = self.collect(self.invoice(100))
        lines = self.load(self.one(-100, returned("SOMETHING/ELSE", "AM04")))
        self.assertFalse(lines.is_reconciled)
        self.assertFalse(order.payment_ids.pan_return_id)

    def test_registered_before_the_statement(self):
        order = self.collect(self.invoice(100))
        self.by_hand(order.payment_ids, fee=2)
        lines = self.load(self.one(-102, returned(order.payment_ids.memo)))
        self.assertTrue(lines.is_reconciled)
        self.assertEqual(self.balance(self.fees), Decimal("2.00"))
        self.assertEqual(self.balance(self.way), Decimal("100.00"))

    def test_returned_before_the_money_came(self):
        """The bank takes a refused one out of the amount of the day"""
        order = self.collect(self.invoice(100) | self.invoice(50, self.customers[1]))
        refused = order.payment_ids.filtered(lambda p: p.amount == 50)
        self.by_hand(refused)
        line = self.bank_line(100, order.payment_lot_ids.name)
        self.assertTrue(line.is_reconciled)
        self.assertEqual(self.balance(self.way), Decimal("0.00"))
