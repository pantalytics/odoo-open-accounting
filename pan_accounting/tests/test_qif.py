# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""QIF files, as the bookkeeper. The amounts and days expected are typed here."""

import base64
from datetime import date

from odoo.exceptions import UserError
from odoo.tests import new_test_user, tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

EUROPE = """!Type:Bank\r
D31/05/2026\r
T1.250,50\r
PDe Vries B.V.\r
MINV/2026/00007\r
^\r
D01/06/2026\r
T-75,46\r
PEnergie Één\r
N1001\r
^\r
D02/06/2026\r
T-1.000,00\r
PRent\r
MJune\r
^\r
"""


@tagged("post_install", "-at_install")
class TestQif(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        cls.bank = cls.company_data["default_journal_bank"]
        cls.other = cls.bank.copy({"name": "Savings", "code": "SAV"})
        cls.bookkeeper = new_test_user(
            cls.env,
            login="pan_qif",
            groups="base.group_user,account.group_account_user",
            company_id=cls.company.id,
        )

    def load(self, text, journal=None, encoding="utf-8", **context):
        if journal := self.other if journal is None else journal:
            context["journal_id"] = journal.id
        wizard = (
            self.env["account.statement.import"]
            .with_user(self.bookkeeper)
            .with_context(**context)
            .create(
                {
                    "statement_file": base64.b64encode(text.encode(encoding)),
                    "statement_filename": "bank.qif",
                }
            )
        )
        return self.env["account.bank.statement"].browse(
            wizard._import_file()["statement_ids"]
        )

    def found(self, statement):
        self.env.flush_all()
        self.env.cr.execute(
            """SELECT m.date, l.amount::float8, l.payment_ref, l.partner_name
                 FROM account_bank_statement_line l JOIN account_move m ON m.id = l.move_id
                WHERE l.statement_id = %s ORDER BY m.date, l.sequence""",
            (statement.id,),
        )
        return self.env.cr.fetchall()

    def test_europe(self):
        """The days and amounts as banks here write them, on the journal it started from"""
        for encoding in ("utf-8", "utf-8-sig", "cp1252"):
            with self.subTest(encoding), self.env.cr.savepoint() as savepoint:
                statement = self.load(EUROPE, encoding=encoding)
                self.assertEqual(statement.journal_id, self.other)
                self.assertEqual(
                    self.found(statement),
                    [
                        (
                            date(2026, 5, 31),
                            1250.5,
                            "De Vries B.V.: INV/2026/00007",
                            "De Vries B.V.",
                        ),
                        (date(2026, 6, 1), -75.46, "Energie Één", "Energie Één"),
                        (date(2026, 6, 2), -1000.0, "Rent: June", "Rent"),
                    ],
                )
                self.assertEqual(
                    (statement.balance_start, statement.balance_end_real), (0, 175.04)
                )
                self.assertTrue(statement.is_valid and statement.is_complete)
                savepoint.rollback()
                self.env.invalidate_all()

    def test_america(self):
        """With Quicken's opening balance, a split and a list of categories before it"""
        statement = self.load(
            "!Type:Cat\nNFood\nE\n^\n!Account\nNChecking\nTBank\n^\n!Type:Bank\n"
            "D1/ 1'26\nT5,000.00\nPOpening Balance\nL[Checking]\n^\n"
            "D1/13'26\nU-1,234.56\nT-1,234.56\nCX\nPShop\nSFood\n$-1,000.00\nSOther\n$-234.56\n^\n"
            "D2/ 3'26\nT.99\nMInterest\n^\n"
        )
        self.assertEqual(
            [row[:3] for row in self.found(statement)],
            [
                (date(2026, 1, 13), -1234.56, "Shop"),
                (date(2026, 2, 3), 0.99, "Interest"),
            ],
        )
        self.assertEqual(
            (statement.balance_start, statement.balance_end_real), (5000, 3766.43)
        )

    def test_which_is_the_month(self):
        """Without a day above twelve: a dash is ours, a slash is as the user writes it"""
        self.env["res.lang"]._activate_lang("nl_NL")
        for lang, text, expected in (
            ("en_US", "05/06/2026", date(2026, 5, 6)),
            ("nl_NL", "05/06/2026", date(2026, 6, 5)),
            ("en_US", "05-06-26", date(2026, 6, 5)),
            ("en_US", "05.06.2026", date(2026, 6, 5)),
            ("en_US", "2026-05-06", date(2026, 5, 6)),
        ):
            with self.subTest(lang=lang, text=text):
                statement = self.load(
                    f"!Type:Bank\nD{text}\nT1.00\nP{lang}{text}\n^\n", lang=lang
                )
                self.assertEqual(self.found(statement)[0][0], expected)

    def test_twice(self):
        """The same file again, and one that overlaps"""
        self.load(EUROPE)
        with self.assertRaisesRegex(UserError, "in the books already"):
            self.load(EUROPE)
        statement = self.load(EUROPE + "D03/06/2026\r\nT-5,00\r\nPCosts\r\n^\r\n")
        self.assertEqual([row[1] for row in self.found(statement)], [-5])

    def test_no_guesses(self):
        """No journal is chosen for the user, and a name is not a contact that is known"""
        with self.assertRaisesRegex(UserError, "right bank journal"):
            self.load(EUROPE, journal=False)
        self.env["res.partner"].create({"name": "Holding De Vries B.V. Rent"})
        lines = self.load(EUROPE).line_ids
        self.assertFalse(
            lines.filtered(lambda ln: ln.partner_id and not ln.pan_contact_guessed)
        )
        self.assertFalse(any(lines.mapped("is_reconciled")))

    def test_an_invoice_is_paid(self):
        invoice = self.init_invoice(
            "out_invoice", self.partner_a, "2026-05-01", amounts=[1250.5]
        )
        invoice.invoice_line_ids.tax_ids = False
        invoice.action_post()
        text = EUROPE.replace("INV/2026/00007", invoice.name)
        self.load(text, _test_account_reconcile_oca=True)
        self.assertEqual(invoice.amount_residual, 0)

    def test_refused(self):
        head, rest = "!Type:Bank\n", "\nPx\n^\n"
        for text, message in (
            ("!Type:Invst\nD1/1/26\nT5\n^\n", "no transactions of a bank"),
            (head + "D1/1/26\nT5" + rest + head + "D1/1/26\nT5" + rest, "several"),
            (head + "D31/31/2026\nT5" + rest, "not a date"),
            (head + "Dyesterday\nT5" + rest, "not a date"),
            (head + "T5" + rest, "not a date"),
            (head + "D1/1/26\nTabc" + rest, "not an amount"),
            (head + "D1/1/26\nT1,23,456.00" + rest, "not an amount"),
            (head + "D1/1/26" + rest, "not an amount"),
            (head + "D1/1/26\nT5" + rest + "D2/1/26\nT", "not complete"),
        ):
            with self.subTest(text=text), self.assertRaisesRegex(UserError, message):
                self.load(text)
        self.assertFalse(
            self.env["account.bank.statement"].search(
                [("journal_id", "=", self.other.id)]
            )
        )

    def test_a_currency(self):
        """The file names none: it is that of the journal"""
        yen = self.env.ref("base.JPY")
        yen.active = True
        self.other.currency_id = yen
        line = self.load("!Type:Bank\nD31/5/26\nT12.345\nPx\n^\n").line_ids
        self.assertEqual((line.currency_id, line.amount), (yen, 12345))
