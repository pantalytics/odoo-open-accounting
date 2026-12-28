# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""What is in the books twice, and what is missing between two statements. The pairs are
found here in Python as well, line against line."""

from random import Random

from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import new_test_user, tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


@tagged("post_install", "-at_install")
class TestBankChecks(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        cls.bank = cls.company_data["default_journal_bank"]
        cls.savings = cls.bank.copy({"name": "Savings", "code": "SAV"})
        cls.bookkeeper = new_test_user(
            cls.env,
            login="bank_checks",
            groups="base.group_user,account.group_account_user",
            company_id=cls.company.id,
        )

    def line(self, day, amount, text="x", journal=None, **vals):
        return self.env["account.bank.statement.line"].create(
            {
                "journal_id": (journal or self.bank).id,
                "date": day,
                "amount": amount,
                "payment_ref": text,
                **vals,
            }
        )

    def statement(self, start, *lines, end=None):
        """lines: (day, amount)"""
        total = start + sum(amount for _day, amount in lines)
        return self.env["account.bank.statement"].create(
            {
                "balance_start": start,
                "balance_end_real": total if end is None else end,
                "line_ids": [
                    Command.create(
                        {
                            "journal_id": self.bank.id,
                            "date": day,
                            "amount": amount,
                            "payment_ref": f"{day} {amount}",
                        }
                    )
                    for day, amount in lines
                ],
            }
        )

    def duplicates(self, journal=None):
        action = (journal or self.bank).with_user(self.bookkeeper).pan_open_duplicates()
        self.assertEqual(action["context"], {"search_default_possible_duplicate": True})
        return self.env["account.bank.statement.line"].search(
            [*action["domain"], ("pan_possible_duplicate", "=", True)]
        )

    def test_what_is_a_duplicate(self):
        a, b = self.partner_a.id, self.partner_b.id
        # A contact person is the same contact
        person = self.env["res.partner"].create({"name": "P", "parent_id": a}).id
        pairs = [
            (("2026-05-01", 10, "Invoice 7"), {}),
            (("2026-05-01", 10, " invoice  7"), {}),
            (("2026-05-02", 20, "one"), {"partner_id": a}),
            (("2026-05-02", 20, "two"), {"partner_id": person}),
            (("2026-05-03", 30, "one"), {"account_number": "NL91 ABNA 0417 1643 00"}),
            (("2026-05-03", 30, "two"), {"account_number": "nl91abna0417164300"}),
        ]
        others = [
            (("2026-05-04", 10, "Invoice 7"), {}),  # another day
            (("2026-05-01", 11, "Invoice 7"), {}),  # another amount
            (("2026-05-01", -10, "Invoice 7"), {}),  # and back
            (("2026-05-01", 10, "Invoice 7", self.savings), {}),  # another bank
            (("2026-05-02", 20, "three"), {"partner_id": b}),
            (("2026-05-02", 20, "four"), {}),
            (("2026-05-05", 0, "zero"), {}),
            (("2026-05-05", 0, "zero"), {}),
        ]
        same = self.env["account.bank.statement.line"]
        for args, vals in pairs:
            same += self.line(*args, **vals)
        for args, vals in others:
            self.line(*args, **vals)
        self.assertEqual(self.duplicates(), same)
        self.assertFalse(self.duplicates(self.savings))
        everything = self.env["account.bank.statement.line"].search([])
        self.assertEqual(everything.filtered("pan_possible_duplicate"), same)
        rest = everything.search([("pan_possible_duplicate", "=", False)])
        self.assertEqual(rest, everything - same)

    def test_random_lines(self):
        random = Random(5)
        rows = {}
        for _number in range(150):
            facts = (
                random.choice((self.bank, self.savings)),
                f"2026-05-{random.randint(1, 6):02}",
                random.choice((5, 7.5, -5)),
                random.choice(("a", "b", "c", "d", "e")),
                random.choice((self.partner_a, self.partner_b, None, None)),
            )
            journal, day, amount, text, partner = facts
            line = self.line(
                day, amount, text, journal, partner_id=partner and partner.id
            )
            rows[line] = facts
        expected = {
            line
            for line, (journal, day, amount, text, partner) in rows.items()
            for other, (*key, their_text, their_partner) in rows.items()
            if other != line
            and key == [journal, day, amount]
            and (text == their_text or (partner and partner == their_partner))
        }
        found = self.duplicates() + self.duplicates(self.savings)
        self.assertEqual(set(found), expected)
        self.assertTrue(0 < len(expected) < 150)

    def book(self, line):
        _bank, suspense, _other = line._seek_for_lines()
        suspense.account_id = self.company_data["default_account_revenue"]

    def test_delete(self):
        """Odoo's own rules: not from a statement that adds up, not in a locked period, and
        an invoice that was paid with it is open again"""
        first, second = (self.line("2026-05-01", 100, "INV") for _i in range(2))
        invoice = self.init_invoice(
            "out_invoice", self.partner_a, "2026-05-01", amounts=[100]
        )
        invoice.invoice_line_ids.tax_ids = False
        invoice.action_post()
        # Odoo locks no period with open transactions
        self.book(first)
        _bank, suspense, _other = second._seek_for_lines()
        item = invoice.line_ids.filtered(
            lambda line: line.account_type == "asset_receivable"
        )
        suspense.account_id = item.account_id
        (suspense + item).reconcile()
        self.assertEqual(invoice.amount_residual, 0)
        self.company.fiscalyear_lock_date = "2026-05-31"
        with self.assertRaises(UserError), self.env.cr.savepoint():
            second.with_user(self.bookkeeper).unlink()
        self.company.fiscalyear_lock_date = False
        statement = self.env["account.bank.statement"].create(
            {
                "balance_start": 0,
                "balance_end_real": 100,
                "line_ids": [Command.set(second.ids)],
            }
        )
        self.assertTrue(statement.is_valid and statement.is_complete)
        with self.assertRaisesRegex(UserError, "valid statement"):
            second.with_user(self.bookkeeper).unlink()
        statement.with_user(self.bookkeeper).unlink()
        second.with_user(self.bookkeeper).unlink()
        self.assertEqual(invoice.amount_residual, 100)
        self.assertFalse(self.duplicates())
        self.assertTrue(first.exists())

    def test_delete_hashed(self):
        lines = [self.line("2026-05-01", 100, "INV") for _i in range(2)]
        for line in lines:
            self.book(line)
        self.bank.restrict_mode_hash_table = True
        moves = lines[0].move_id + lines[1].move_id
        moves.button_hash()
        self.assertTrue(all(moves.mapped("inalterable_hash")))
        with self.assertRaises(UserError):
            lines[1].with_user(self.bookkeeper).unlink()

    def test_gap(self):
        """100 to 130, then a statement that starts at 175: 45 is missing. Of that 20 comes
        in later without a statement, so 25 is left."""
        first = self.statement(100, ("2026-05-01", 30))
        second = self.statement(175, ("2026-05-10", 5), ("2026-05-11", -1))
        third = self.statement(179, ("2026-05-12", 1))
        self.assertEqual([st.pan_gap for st in (first, second, third)], [0, 45, 0])
        self.line("2026-05-05", 20)
        # On the day of the last one, but after it
        self.env.invalidate_all()
        self.assertEqual((first + second + third).mapped("pan_gap"), [0, 25, 0])
        self.line("2026-05-13", 500)
        self.env.invalidate_all()
        self.assertEqual(second.pan_gap, 25)
        self.assertTrue(self.bank.has_invalid_statements)
        action = self.bank.with_user(self.bookkeeper).open_invalid_statements_action()
        self.assertEqual(action["context"], {"search_default_invalid": True})
        found = self.env["account.bank.statement"].search(
            [
                *action["domain"],
                "|",
                ("is_valid", "=", False),
                ("is_complete", "=", False),
            ]
        )
        self.assertEqual(found, second)
        first.balance_end_real = 155
        self.env.invalidate_all()
        self.assertEqual(second.pan_gap, 0)

    def test_gap_of_a_new_statement(self):
        """The form of a statement that is not saved yet"""
        self.statement(100, ("2026-05-01", 30))
        self.assertFalse(self.env["account.bank.statement"].new({}).pan_gap)

    def test_rights(self):
        self.line("2026-05-01", 1)
        self.line("2026-05-01", 1)
        Line = self.env["account.bank.statement.line"]
        domain = [("pan_possible_duplicate", "=", True)]
        for name in ("readonly", "invoice", "user"):
            user = new_test_user(
                self.env,
                f"checks_{name}",
                f"account.group_account_{name}",
                company_id=self.company.id,
            )
            self.assertEqual(Line.with_user(user).search_count(domain), 2)
        with self.assertRaises(AccessError):
            Line.with_user(
                self.env["res.users"].search([("login", "=", "checks_readonly")])
            ).search(domain, limit=1).unlink()

    def test_open_a_row(self):
        action = self.bank.with_user(self.bookkeeper).pan_open_duplicates()
        self.assertEqual([kind for _view, kind in action["views"]], ["list", "form"])
        form = self.env["account.bank.statement.line"].get_view(action["views"][1][0])
        self.assertIn("move_id", form["arch"])

    def test_another_company(self):
        """The lines of a company the user has no access to stay out of it"""
        other = self.setup_other_company(name="Second")
        for _number in range(2):
            self.line("2026-05-01", 9, journal=other["default_journal_bank"])
        Line = self.env["account.bank.statement.line"].with_user(self.bookkeeper)
        self.assertFalse(Line.search([("pan_possible_duplicate", "=", True)]))
