# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""What an import books by itself. OCA skips that in tests, so here it is switched on."""

from odoo import Command, fields
from odoo.tests import tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


@tagged("post_install", "-at_install")
class TestAutoReconcile(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        cls.bank = cls.company_data["default_journal_bank"]
        cls.today = fields.Date.context_today(cls.company)

    def invoice(self, amount, name=None, move_type="out_invoice", **vals):
        move = self.env["account.move"].create(
            {
                "move_type": move_type,
                "partner_id": self.partner_a.id,
                "invoice_date": self.today,
                "invoice_payment_term_id": False,
                "invoice_line_ids": [
                    Command.create(
                        {"name": "Work", "price_unit": amount, "tax_ids": []}
                    )
                ],
                **({"name": name} if name else {}),
                **vals,
            }
        )
        move.action_post()
        return move

    def imported(self, *lines, **vals):
        """Bank lines as an import makes them: all at once"""
        return (
            self.env["account.bank.statement.line"]
            .with_context(_test_account_reconcile_oca=True)
            .create(
                [
                    {
                        "journal_id": self.bank.id,
                        "date": self.today,
                        "payment_ref": label,
                        "amount": amount,
                        **vals,
                    }
                    for label, amount in lines
                ]
            )
        )

    def test_a_text_that_says_nothing(self):
        """One invoice is open: a receipt without a word about it does not pay it"""
        invoice = self.invoice(100.0, "INV/2026/00012")
        labels = ("/", "%", "_", "INV", "2026", "i", " ", "INV/2026/")
        lines = self.imported(*((label, 55.0) for label in labels))
        for line, label in zip(lines, labels, strict=True):
            self.assertFalse(line.is_reconciled, label)
        self.assertEqual(invoice.amount_residual, 100.0)

    def test_the_number_in_a_sentence(self):
        for text in (
            "INV/2026/00012",
            "inv 2026-00012",
            "Invoice INV/2026/00012, thank you",
            "SEPA 12-12 inv/2026/00012",
        ):
            invoice = self.invoice(100.0, f"INV/2026/{self.next_number():05d}")
            line = self.imported((text.replace("00012", invoice.name[-5:]), 100.0))
            self.assertTrue(line.is_reconciled, text)
            self.assertEqual(invoice.payment_state, "paid", text)

    number = 11

    def next_number(self):
        self.number += 1
        return self.number

    def test_the_number_of_another_invoice(self):
        """INV/2026/0001 is not in INV/2026/00012"""
        invoice = self.invoice(100.0, "INV/2026/0001")
        line = self.imported(("Payment INV/2026/00012", 100.0))
        self.assertFalse(line.is_reconciled)
        self.assertEqual(invoice.amount_residual, 100.0)

    def test_a_part_of_the_number(self):
        invoice = self.invoice(100.0, "INV/2026/00012")
        self.assertFalse(self.imported(("00012", 99.0)).is_reconciled)
        self.assertTrue(self.imported(("00012", 100.0)).is_reconciled)
        self.assertEqual(invoice.payment_state, "paid")

    def test_a_part_of_the_amount(self):
        invoice = self.invoice(100.0, "INV/2026/00012")
        self.assertTrue(self.imported(("INV/2026/00012 part 1", 40.0)).is_reconciled)
        self.assertEqual(invoice.amount_residual, 60.0)
        # more than what is open is for a person
        self.assertFalse(self.imported(("INV/2026/00012 rest", 75.0)).is_reconciled)
        self.assertEqual(invoice.amount_residual, 60.0)

    def test_two_invoices_in_one_text(self):
        first = self.invoice(100.0, "INV/2026/00012")
        second = self.invoice(100.0, "INV/2026/00013")
        line = self.imported(("INV/2026/00012 INV/2026/00013", 100.0))
        self.assertFalse(line.is_reconciled)
        self.assertEqual(first.amount_residual + second.amount_residual, 200.0)

    def test_paid_twice_in_one_file(self):
        """The import goes on, and the second payment waits for the user"""
        invoice = self.invoice(100.0, "INV/2026/00012")
        lines = self.imported(("INV/2026/00012", 100.0), ("INV/2026/00012", 100.0))
        self.assertEqual(sorted(lines.mapped("is_reconciled")), [False, True])
        self.assertEqual(invoice.payment_state, "paid")

    def test_paid_in_two_parts_in_one_file(self):
        invoice = self.invoice(100.0, "INV/2026/00012")
        lines = self.imported(("INV/2026/00012", 40.0), ("INV/2026/00012", 60.0))
        self.assertEqual(lines.mapped("is_reconciled"), [True, True])
        self.assertEqual(invoice.payment_state, "paid")

    def test_a_bill(self):
        bill = self.invoice(
            80.0, move_type="in_invoice", payment_reference="F 2026-778"
        )
        self.assertFalse(self.imported(("Bill F2026-778", 80.0)).is_reconciled)
        self.assertTrue(self.imported(("Bill f 2026 778", -80.0)).is_reconciled)
        self.assertEqual(bill.payment_state, "paid")

    def test_another_currency(self):
        """100 dollars do not pay an invoice of 100 euros"""
        other = self.setup_other_currency("EUR")
        invoice = self.invoice(100.0, "INV/2026/00012", currency_id=other.id)
        self.assertFalse(self.imported(("Thanks INV/2026/00012", 100.0)).is_reconciled)
        self.assertEqual(invoice.amount_residual, 100.0)

    def test_two_users_at_once(self):
        """The invoice is paid once, and the other payment stays to do"""
        invoice = self.invoice(100.0, "INV/2026/00012")
        lines = self.env["account.bank.statement.line"]
        for _user in range(2):
            line = lines.create(
                {
                    "journal_id": self.bank.id,
                    "date": self.today,
                    "payment_ref": "INV/2026/00012",
                    "amount": 100.0,
                }
            )
            self.assertTrue(line.can_reconcile)
            lines |= line
        lines[0].reconcile_bank_line()
        lines[1].reconcile_bank_line()
        self.assertEqual(invoice.payment_state, "paid")
        self.assertFalse(lines[1].is_reconciled)
        lines[0].unreconcile_bank_line()
        self.assertEqual(invoice.amount_residual, 100.0)
        self.assertFalse(lines[0].is_reconciled)

    def rule(self, **vals):
        line = {
            "amount_type": "percentage_st_line",
            "amount_string": "100",
            "account_id": self.company_data["default_account_expense"].id,
            "label": "Costs",
            **vals.pop("line", {}),
        }
        return self.env["account.reconcile.model"].create(
            {
                "name": "Costs",
                "trigger": "auto_reconcile",
                "line_ids": [Command.create(line)],
                **vals,
            }
        )

    def booked(self, line):
        expense = self.company_data["default_account_expense"]
        items = line.move_id.line_ids.filtered(lambda ln: ln.account_id == expense)
        return sum(items.mapped("balance"))

    def test_rule_for_amounts_between(self):
        self.rule(match_amount="between", match_amount_min=10, match_amount_max=50)
        lines = self.imported(("a", 5.0), ("b", 30.0), ("c", 70.0))
        self.assertEqual(lines.mapped("is_reconciled"), [False, True, False])

    def test_rule_with_a_percentage_of_the_bank_line(self):
        self.rule(match_label="contains", match_label_param="fee")
        for amount in (30.0, -30.0):
            for partner in (False, self.partner_a.id):
                line = self.imported(("fee", amount), partner_id=partner)
                self.assertTrue(line.is_reconciled)
                self.assertEqual(self.booked(line), -amount)
                self.assertEqual(len(line.move_id.line_ids), 2)

    def test_rule_on_a_line_in_a_foreign_currency(self):
        other = self.setup_other_currency("EUR")
        for kind in ("percentage", "percentage_st_line"):
            rule = self.rule(
                match_label="contains",
                match_label_param="fee",
                line={"amount_type": kind},
            )
            line = self.imported(
                ("fee", -30.0), foreign_currency_id=other.id, amount_currency=-70.0
            )
            self.assertTrue(line.is_reconciled, kind)
            self.assertEqual(self.booked(line), 30.0, kind)
            self.assertEqual(sum(line.move_id.line_ids.mapped("amount_currency")), 40.0)
            rule.active = False
