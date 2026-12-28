# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""OFX and CSV files, as the bookkeeper."""

import base64
import io
import zipfile
from datetime import date
from unittest.mock import patch

from odoo.exceptions import UserError
from odoo.tests import new_test_user, tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

MODULE = "odoo.addons.pan_accounting"

OFX = """OFXHEADER:100
DATA:OFXSGML
VERSION:102
SECURITY:NONE
ENCODING:USASCII
CHARSET:1252
COMPRESSION:NONE
OLDFILEUID:NONE
NEWFILEUID:NONE

<OFX><SIGNONMSGSRSV1><SONRS><STATUS><CODE>0<SEVERITY>INFO</STATUS><DTSERVER>20240911
<LANGUAGE>ENG</SONRS></SIGNONMSGSRSV1><BANKMSGSRSV1><STMTTRNRS><TRNUID>1
<STATUS><CODE>0<SEVERITY>INFO</STATUS><STMTRS><CURDEF>%s<BANKACCTFROM><BANKID>1
<ACCTID>123456789<ACCTTYPE>CHECKING</BANKACCTFROM><BANKTRANLIST><DTSTART>20240901
<DTEND>20240910<STMTTRN><TRNTYPE>CREDIT<DTPOSTED>20240905<TRNAMT>250.10<FITID>A1
<NAME>Harbour Bakery</STMTTRN><STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20240906
<TRNAMT>-12.95<FITID>A2<NAME>Costs</STMTTRN></BANKTRANLIST><LEDGERBAL><BALAMT>237.15
<DTASOF>20240910</LEDGERBAL></STMTRS></STMTTRNRS></BANKMSGSRSV1></OFX>"""

HEAD = "Date;Amount;Balance;Description\n"
NEWEST_FIRST = (
    HEAD
    + "12-09-2024;-160,00;2.340,00;Paper\n"
    + "12-09-2024;1.250,00;2.500,00;Order 77\n"
    + "10-09-2024;250,00;1.250,00;Thanks €\n"
)


@tagged("post_install", "-at_install")
class TestBankFiles(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        cls.bank = cls.company_data["default_journal_bank"]
        cls.bookkeeper = new_test_user(
            cls.env,
            login="pan_bank_files",
            groups="base.group_user,account.group_account_user",
            company_id=cls.company.id,
            company_ids=cls.company.ids,
        )
        cls.mapping = (
            cls.env["account.statement.import.sheet.mapping"]
            .with_user(cls.bookkeeper)
            .create(
                {
                    "name": "My bank",
                    "timestamp_format": "DD-MM-YYYY",
                    "delimiter": "semicolon",
                    "float_thousands_sep": "dot",
                    "float_decimal_sep": "comma",
                    "timestamp_column": "Date",
                    "amount_column": "Amount",
                    "balance_column": "Balance",
                    "description_column": "Description",
                }
            )
        )

    def test_a_big_file_is_matched_later(self):
        """However it is cut in files: the user waits for all of them together"""
        rows = [f"{n:02}-09-2024;{n},50;Sale {n}\n" for n in range(1, 10)]
        self.mapping.balance_column = False
        archive = io.BytesIO()
        with zipfile.ZipFile(archive, "w") as files:
            for n in range(3):
                files.writestr(
                    f"{n}.csv",
                    "Date;Amount;Description\n" + "".join(rows[3 * n : 3 * n + 3]),
                )
        for limit, later in ((9, 0), (5, 9)):
            with (
                patch(
                    f"{MODULE}.wizards.account_statement_import.MATCH_AT_ONCE", limit
                ),
                patch.object(
                    type(self.env["ir.cron"]), "_trigger", autospec=True
                ) as trigger,
            ):
                _count, told = self.told(
                    archive.getvalue(), "all.zip", _test_account_reconcile_oca=True
                )
            lines = self.env["account.bank.statement.line"].search(
                [("journal_id", "=", self.bank.id)]
            )
            self.assertEqual(len(lines), 9)
            self.assertEqual(len(lines.filtered("pan_to_match")), later)
            self.assertEqual(sum("in the next few" in text for text in told), later > 0)
            self.assertEqual(trigger.called, later > 0)
            lines.statement_id.unlink()
            lines.exists().unlink()

    def test_a_file_that_takes_longer_than_the_server_allows(self):
        rows = "".join(f"{n:02}-09-2024;{n},50;Sale {n}\n" for n in range(1, 10))
        self.mapping.balance_column = False
        limits = {"limit_time_real": 0.24, "limit_time_cpu": 0.09, "workers": 0}
        wizards = f"{MODULE}.wizards.account_statement_import"
        with patch(f"{wizards}.request", True), patch(f"{wizards}.config", limits):
            with self.assertRaisesRegex(UserError, "at most 8 "):
                self.load("Date;Amount;Description\n" + rows, mapping=self.mapping)
            limits["workers"] = 2
            with self.assertRaisesRegex(UserError, "at most 3 "):
                self.load("Date;Amount;Description\n" + rows, mapping=self.mapping)
            limits.update(limit_time_real=0, limit_time_cpu=0)
            made = self.load("Date;Amount;Description\n" + rows, mapping=self.mapping)
        self.assertEqual(len(made.line_ids), 9)

    def test_many_lines_are_made_in_parts(self):
        lines = f"{MODULE}.models.account_bank_statement_line"
        rows = "".join(f"{n:02}-09-2024;{n},50;Sale {n}\n" for n in range(1, 10))
        self.mapping.balance_column = False
        with patch(f"{lines}.CREATE_PER_BATCH", 4):
            made = self.load("Date;Amount;Description\n" + rows, mapping=self.mapping)
        self.assertEqual(
            made.line_ids.sorted("date").mapped("payment_ref"),
            [f"Sale {n}" for n in range(1, 10)],
        )
        self.assertEqual(made.balance_end, sum(range(1, 10)) + 4.5)

    def load(self, text, name="statement.csv", mapping=None, **context):
        """From the card of the bank journal, unless the context says otherwise"""
        context = {"journal_id": self.bank.id, **context}
        wizard = (
            self.env["account.statement.import"]
            .with_user(self.bookkeeper)
            .with_company(self.company)
            .with_context(**context)
            .create(
                {
                    "statement_file": base64.b64encode(text.encode()),
                    "statement_filename": name,
                    "sheet_mapping_id": mapping and mapping.id,
                }
            )
        )
        return self.env["account.bank.statement"].browse(
            wizard._import_file()["statement_ids"]
        )

    def test_ofx(self):
        self.bank.bank_account_id = self.env["res.partner.bank"].create(
            {"acc_number": "123456789", "partner_id": self.company.partner_id.id}
        )
        text = OFX % self.company.currency_id.name
        statement = self.load(text, "statement.ofx", journal_id=False)
        self.assertEqual(sorted(statement.line_ids.mapped("amount")), [-12.95, 250.1])
        self.assertEqual(statement.journal_id, self.bank)
        with self.assertRaises(UserError):
            self.load(text, "statement.ofx", journal_id=False)

    def test_csv_newest_first(self):
        self.assertEqual(self.mapping.timestamp_format, "%d-%m-%Y")
        statement = self.load(NEWEST_FIRST, mapping=self.mapping)
        self.assertEqual(
            (statement.balance_start, statement.balance_end_real), (1000.0, 2340.0)
        )
        lines = statement.line_ids.sorted("date")
        self.assertEqual(lines[0].date, date(2024, 9, 10))
        self.assertEqual(lines[0].payment_ref, "Thanks €")
        self.assertEqual(sorted(lines.mapped("amount")), [-160.0, 250.0, 1250.0])

    def test_csv_of_one_day(self):
        text = "\n".join(NEWEST_FIRST.splitlines()[:3])
        statement = self.load(text, mapping=self.mapping)
        self.assertEqual(
            (statement.balance_start, statement.balance_end_real), (1250.0, 2340.0)
        )

    def test_csv_downloads_that_overlap(self):
        self.load(NEWEST_FIRST, "september.csv", self.mapping)
        with self.assertRaises(UserError):
            self.load(NEWEST_FIRST, "september (1).csv", self.mapping)
        more = NEWEST_FIRST.replace(HEAD, HEAD + "13-09-2024;5,00;2.345,00;New\n")
        statement = self.load(more, "later.csv", self.mapping)
        self.assertEqual(statement.line_ids.mapped("amount"), [5.0])

    def test_csv_with_a_word_as_reference(self):
        """iDEAL is what they all have, so it does not say that two are one."""
        head = "Date;Amount;Kind;Description\n"
        self.mapping.write({"balance_column": False, "reference_column": "Kind"})
        ann = "10-09-2024;25,00;iDEAL;Ann Order 1\n"
        bob = "10-09-2024;25,00;iDEAL;Bob Order 2\n"
        cor = "10-09-2024;30,00;iDEAL;Cor Order 3\n"
        self.load(head + ann, "1.csv", self.mapping)
        statement = self.load(head + bob + cor, "2.csv", self.mapping)
        self.assertEqual(
            sorted(statement.line_ids.mapped("payment_ref")),
            ["Bob Order 2", "Cor Order 3"],
        )
        with self.assertRaisesRegex(UserError, "Ann Order 1"):
            self.load(head + ann + bob + cor, "3.csv", self.mapping)

    def told(self, text, name, **context):
        """The number of transactions booked, and the notifications"""
        context = {"journal_id": self.bank.id, **context}
        wizard = (
            self.env["account.statement.import"]
            .with_user(self.bookkeeper)
            .with_company(self.company)
            .with_context(**context)
            .create(
                {
                    "statement_file": base64.b64encode(
                        text if isinstance(text, bytes) else text.encode()
                    ),
                    "statement_filename": name,
                    "sheet_mapping_id": self.mapping.id,
                }
            )
        )
        result = wizard._import_file()
        found = self.env["account.bank.statement"].browse(result["statement_ids"])
        return len(found.line_ids), result["notifications"]

    def month(self, words, days=range(1, 15)):
        self.mapping.balance_column = False
        return "Date;Amount;Description\n" + "".join(
            f"{day:02}-09-2024;{day},50;{words} {day}\n" for day in days
        )

    def test_csv_repeated_in_other_words(self):
        """Another column as the description: book it, and say it in one sentence."""
        self.told(self.month("Name", range(1, 13)), "1.csv")
        count, told = self.told(self.month("Kind"), "2.csv")
        self.assertEqual(count, 14)
        self.assertEqual(len(told), 1)
        self.assertIn("12 of the 14 transactions", told[0])
        self.assertIn("may have been imported before", told[0])

    def test_csv_with_one_equal_amount(self):
        """Not the period again: name the one."""
        self.told(self.month("Name", [3]), "1.csv")
        count, told = self.told(self.month("Kind"), "2.csv")
        self.assertEqual(count, 14)
        self.assertEqual(len(told), 1)
        self.assertRegex(told[0], "09/03/2024 .*3.50.* Kind 3")
        self.assertNotIn("Kind 4", told[0])

    def test_csv_ordinary_files(self):
        """Another day, equal amounts in one file, a longer download: no warning."""
        ten = "".join(f"05-09-2024;10,00;Ticket {nr}\n" for nr in range(5))
        first = self.month("Name", range(1, 5)) + ten
        self.assertEqual(self.told(first, "1.csv"), (9, []))
        later = self.month("Name", range(6, 9)).replace(";6,50", ";10,00")
        self.assertEqual(self.told(later, "2.csv"), (3, []))

    def test_csv_one_in_the_books_doubts_one(self):
        """One of 10 is there: that says nothing of the four others."""
        self.told(self.month("Name", []) + "05-09-2024;10,00;Bus\n", "1.csv")
        ten = "".join(f"05-09-2024;10,00;Ticket {nr}\n" for nr in range(5))
        _count, told = self.told(self.month("Name", []) + ten, "2.csv")
        self.assertEqual("".join(told).count("Ticket"), 1)

    def test_csv_with_other_separators(self):
        """1250.00 is not 125000."""
        with self.assertRaises(UserError):
            self.load(HEAD + "12-09-2024;1250.00;0;Order\n", mapping=self.mapping)

    def test_csv_negative_amounts(self):
        """(12,00) and a real minus sign, as a spreadsheet writes them."""
        text = HEAD + "".join(
            f"1{day}-09-2024;{amount};0;Costs {day}\n"
            for day, amount in enumerate(
                (
                    "(12,00)",
                    "€ (1.250,50)",
                    "\N{MINUS SIGN}7,25",
                    "13,00-",
                    "1.300,75 - EUR",
                    "14,00+",
                    "EUR -15,00",
                )
            )
        )
        self.mapping.balance_column = False
        statement = self.load(text, mapping=self.mapping)
        self.assertEqual(
            sorted(statement.line_ids.mapped("amount")),
            [-1300.75, -1250.5, -15.0, -13.0, -12.0, -7.25, 14.0],
        )

    def test_csv_after_a_manual_entry(self):
        """Entered by hand before: no reference in either, so book it and say so."""
        self.env["account.bank.statement.line"].create(
            {
                "journal_id": self.bank.id,
                "date": "2024-09-10",
                "payment_ref": "Thanks €",
                "amount": 250.0,
            }
        )
        wizard = (
            self.env["account.statement.import"]
            .with_user(self.bookkeeper)
            .with_company(self.company)
            .with_context(journal_id=self.bank.id)
            .create(
                {
                    "statement_file": base64.b64encode(NEWEST_FIRST.encode()),
                    "statement_filename": "statement.csv",
                    "sheet_mapping_id": self.mapping.id,
                }
            )
        )
        result = wizard._import_file()
        self.assertIn("Thanks", "".join(result["notifications"]))

    def test_csv_without_a_mapping(self):
        with self.assertRaisesRegex(UserError, "Choose the mapping"):
            self.load(NEWEST_FIRST)

    def test_csv_from_the_menu(self):
        """A sheet does not say which bank account it is of, also when there is one"""
        with self.assertRaisesRegex(UserError, "which bank account"):
            self.load(NEWEST_FIRST, mapping=self.mapping, journal_id=False)
        second = self.bank.copy({"name": "Second bank"})
        with self.assertRaisesRegex(UserError, "which bank account"):
            self.load(NEWEST_FIRST, mapping=self.mapping, journal_id=False)
        statement = self.load(NEWEST_FIRST, mapping=self.mapping, journal_id=second.id)
        self.assertEqual(statement.journal_id, second)
