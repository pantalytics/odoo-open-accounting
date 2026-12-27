# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""A payment of a known contact, with a text that names no invoice."""

from ast import literal_eval

from lxml import etree

from odoo import Command, fields
from odoo.tests import Form, new_test_user, tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

from ..hooks import mark_untouched_lines


@tagged("post_install", "-at_install")
class TestSameAmount(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        cls.bank = cls.company_data["default_journal_bank"]
        cls.today = fields.Date.context_today(cls.company)
        cls.user = new_test_user(
            cls.env,
            "boek_same",
            groups="base.group_user,account.group_account_user",
            company_id=cls.company.id,
            company_ids=[Command.set(cls.company.ids)],
        )

    def bill(self, amount, move_type="in_invoice", **vals):
        move = self.env["account.move"].create(
            {
                "move_type": move_type,
                "partner_id": self.partner_a.id,
                "invoice_date": self.today,
                "invoice_payment_term_id": False,
                "invoice_line_ids": [
                    Command.create({"name": "x", "price_unit": amount, "tax_ids": []})
                ],
                **vals,
            }
        )
        move.action_post()
        return move

    def line(self, amount, **vals):
        """As an import makes it, and then as somebody opens it"""
        line = (
            self.env["account.bank.statement.line"]
            .with_context(_test_account_reconcile_oca=True)
            .create(
                {
                    "journal_id": self.bank.id,
                    "date": self.today,
                    "payment_ref": "Payment November",
                    "partner_id": self.partner_a.id,
                    "amount": amount,
                    **vals,
                }
            )
        )
        self.env.flush_all()
        self.env.invalidate_all()
        return line.with_user(self.user)

    def button(self, line):
        """Reconcile on the screen, with what the view gives along"""
        view = self.env.ref(
            "account_reconcile_oca.bank_statement_line_form_reconcile_view"
        )
        arch = etree.fromstring(line.get_view(view.id, "form")["arch"])
        context = arch.find(".//button[@name='reconcile_bank_line']").get("context")
        return line.with_context(**literal_eval(context or "{}"))

    def reconcile(self, line):
        return self.button(line).reconcile_bank_line()

    def proposed(self, line):
        self.env.invalidate_all()
        return self.env["account.move.line"].browse(
            line.reconcile_data_info["counterparts"]
        )

    def question(self, action):
        self.assertEqual(action["res_model"], "pan.book.on.account")
        return (
            self.env[action["res_model"]]
            .with_user(self.user)
            .with_context(**action["context"])
            .create({})
        )

    def on_account(self, line):
        rows = line.reconcile_data_info["data"]
        return [row["kind"] for row in rows if row.get("pan_on_account")]

    def test_the_one_with_this_amount(self):
        bill = self.bill(333.0)
        self.bill(200.0)
        line = self.line(-333.0)
        self.assertFalse(line.is_reconciled, "Not by itself")
        self.assertEqual(self.proposed(line).move_id, bill)
        self.assertFalse(self.on_account(line))
        self.assertIsNone(self.reconcile(line))
        self.assertTrue(line.is_reconciled)
        self.assertEqual(bill.payment_state, "paid")

    def test_a_customer_and_a_person_of_it(self):
        invoice = self.bill(80.0, "out_invoice")
        person = self.env["res.partner"].create(
            {"name": "Jan", "parent_id": self.partner_a.id}
        )
        line = self.line(80.0, partner_id=person.id)
        self.assertEqual(self.proposed(line).move_id, invoice)

    def test_other_side_contact_currency_and_company(self):
        money = self.setup_other_currency("CHF", rates=[("2016-01-01", 2.0)])
        self.bill(50.0, "out_invoice")
        self.bill(50.0, partner_id=self.partner_b.id)
        self.bill(50.0, currency_id=money.id)
        line = self.line(-50.0)
        self.assertFalse(self.proposed(line))
        abroad = self.line(-25.0, foreign_currency_id=money.id, amount_currency=-50.0)
        self.assertEqual(self.proposed(abroad).currency_id, money)
        self.assertIsNone(self.reconcile(abroad))
        self.assertTrue(abroad.is_reconciled)

    def test_two_payments_of_one_bill(self):
        """The second one is not for the bill that the first one paid"""
        self.bill(100.0)
        first, second = self.line(-100.0), self.line(-100.0)
        self.assertEqual(self.proposed(first), self.proposed(second))
        self.reconcile(first)
        self.assertFalse(self.proposed(second))
        self.assertEqual(self.on_account(second), ["suspense"])
        self.assertIsNone(self.reconcile(second), "Nothing is open: nothing to ask")
        self.assertTrue(second.is_reconciled)

    def test_two_with_this_amount(self):
        bills = self.bill(100.0) + self.bill(100.0)
        line = self.line(-100.0)
        self.assertFalse(self.proposed(line))
        self.assertEqual(self.on_account(line), ["suspense"])
        wizard = self.question(self.reconcile(line))
        self.assertFalse(line.is_reconciled)
        self.assertEqual(
            wizard.question,
            f"Book on account of {self.partner_a.name}? 2 items are still open.",
        )
        wizard.with_context(pan_ask_first=True).action_book()
        self.assertTrue(line.is_reconciled)
        self.assertEqual(bills.mapped("payment_state"), ["not_paid"] * 2)

    def test_entered_after_the_import(self):
        line = self.line(-70.0)
        self.assertFalse(self.proposed(line))
        bill = self.bill(70.0)
        self.assertEqual(self.proposed(line).move_id, bill)

    def test_what_somebody_chose_stays(self):
        bill = self.bill(100.0)
        small = self.bill(60.0)
        line = self.line(-100.0)
        line.manual_reference = f"account.move.line;{self.proposed(line).id}"
        line.manual_delete = True
        line._onchange_manual_reconcile_reference()
        self.assertFalse(self.proposed(line), "Taken off, and not back by itself")
        self.assertIn("2 items", self.question(self.reconcile(line)).question)
        line.add_account_move_line_id = small.line_ids.filtered("credit")
        line._onchange_add_account_move_line_id()
        self.assertEqual(self.proposed(line).move_id, small)
        self.assertIsNone(self.reconcile(line), "More than the bill is a choice")
        self.assertEqual(small.payment_state, "paid")
        self.assertEqual(bill.payment_state, "not_paid")

    def test_pick_another_one(self):
        """The proposal is no choice: what somebody picks comes in its place"""
        bill, other = self.bill(100.0), self.bill(40.0)
        line = self.line(-100.0)
        self.assertEqual(self.proposed(line).move_id, bill)
        line.add_account_move_line_id = other.line_ids.filtered("credit")
        line._onchange_add_account_move_line_id()
        self.assertEqual(self.proposed(line).move_id, other)
        same = self.line(-100.0)
        same.add_account_move_line_id = bill.line_ids.filtered("credit")
        same._onchange_add_account_move_line_id()
        self.assertFalse(self.proposed(same), "A click takes it off")
        called = self.line(-100.0)
        called._add_account_move_line(bill.line_ids.filtered("credit"))
        self.assertEqual(self.proposed(called).move_id, bill)
        called.reconcile_bank_line()
        self.assertEqual(bill.payment_state, "paid")

    def test_a_model_or_a_write_off(self):
        """No question, and not less the proposal"""
        self.bill(100.0)
        costs = self.company_data["default_account_expense"]
        model = self.env["account.reconcile.model"].create(
            {
                "name": "Fee",
                "line_ids": [
                    Command.create({"account_id": costs.id, "amount_string": "100"})
                ],
            }
        )
        line = self.line(-100.0)
        line.manual_model_id = model
        line._onchange_manual_model_id()
        self.assertIsNone(self.reconcile(line))
        self.assertIn(costs, line.move_id.line_ids.account_id)

    def test_to_check(self):
        self.bill(60.0)
        self.bill(60.0)
        line = self.line(-60.0)
        line.action_to_check()
        self.assertFalse(line.is_reconciled)
        self.assertFalse(line.move_id.checked)

    def on_screen(self, line):
        """A click on a row fills in a field that a test may not write while it hides"""
        name = "account_reconcile_oca.bank_statement_line_form_reconcile_view"
        self.env["ir.ui.view"].create(
            {
                "name": "clicks",
                "model": line._name,
                "inherit_id": self.env.ref(name).id,
                "arch": """<field name="manual_reference" position="attributes">
                    <attribute name="invisible">0</attribute></field>""",
            }
        )
        return Form(
            line, "account_reconcile_oca.bank_statement_line_form_reconcile_view"
        )

    def bank_row(self, line):
        rows = line.reconcile_data_info["data"]
        return next(row["reference"] for row in rows if row["kind"] == "liquidity")

    def test_another_contact(self):
        """The bank named the wrong one: its bill is not paid with this money"""
        wrong = self.bill(200.0)
        right = self.bill(200.0, partner_id=self.partner_b.id)
        line = self.line(-200.0)
        self.assertEqual(self.proposed(line).move_id, wrong)
        with self.on_screen(line) as form:
            form.manual_reference = self.bank_row(line)
            form.manual_partner_id = self.partner_b
            rows = form.reconcile_data_info["data"]
            self.assertEqual(
                {row["partner_id"][0] for row in rows}, {self.partner_b.id}
            )
        self.assertEqual(self.proposed(line).move_id, right)
        self.assertIsNone(self.reconcile(line))
        self.assertEqual(right.payment_state, "paid")
        self.assertEqual(wrong.payment_state, "not_paid")
        self.assertEqual(line.move_id.line_ids.partner_id, self.partner_b)

    def test_another_contact_on_account(self):
        self.bill(100.0)
        self.bill(60.0, partner_id=self.partner_b.id)
        line = self.line(-250.0)
        with self.on_screen(line) as form:
            form.manual_reference = self.bank_row(line)
            form.manual_partner_id = self.partner_b
        wizard = self.question(self.reconcile(line))
        self.assertEqual(
            wizard.question,
            f"Book on account of {self.partner_b.name}? 1 item is still open.",
        )
        wizard.action_book()
        self.assertEqual(line.move_id.line_ids.partner_id, self.partner_b)

    def test_a_contact_where_there_was_none(self):
        bill = self.bill(75.0)
        line = self.line(-75.0, partner_id=False)
        self.assertFalse(self.proposed(line))
        with self.on_screen(line) as form:
            form.manual_reference = self.bank_row(line)
            form.manual_partner_id = self.partner_a
        self.assertEqual(self.proposed(line).move_id, bill)

    def test_the_question_names_who_is_booked(self):
        """What somebody filled in on the row stays, also with another contact on top"""
        self.bill(100.0)
        self.bill(60.0, partner_id=self.partner_b.id)
        line = self.line(-250.0)
        row = line.reconcile_data_info["data"][-1]["reference"]
        with self.on_screen(line) as form:
            form.manual_reference = row
            form.manual_name = "Advance"
        with self.on_screen(line) as form:
            form.manual_reference = self.bank_row(line)
            form.manual_partner_id = self.partner_b
        wizard = self.question(self.reconcile(line))
        self.assertIn(self.partner_a.name, wizard.question)
        wizard.action_book()
        payable = line.move_id.line_ids.filtered(lambda item: item.name == "Advance")
        self.assertEqual(payable.partner_id, self.partner_a)

    def test_a_click_is_no_choice(self):
        """Somebody looks at a row, and another payment settles the bill"""
        bill = self.bill(100.0)
        first, second = self.line(-100.0), self.line(-100.0)
        for row in second.reconcile_data_info["data"]:
            with self.on_screen(second) as form:
                form.manual_reference = row["reference"]
        self.assertEqual(self.proposed(second).move_id, bill)
        self.reconcile(first)
        self.assertFalse(self.proposed(second))

    def test_from_before(self):
        """What the last version kept of a line that nothing was found for"""
        bill = self.bill(45.0)
        line = self.line(-45.0).sudo()
        kept = {**line._default_reconcile_data()}
        line.reconcile_data = kept
        self.assertFalse(self.proposed(line))
        self.env.flush_all()
        mark_untouched_lines(self.env.cr)
        self.assertEqual(self.proposed(line).move_id, bill)
