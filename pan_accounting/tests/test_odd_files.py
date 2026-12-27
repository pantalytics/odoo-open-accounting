# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""Files that people really upload: broken, of the wrong kind, or written by a bank with
its own ideas. The right amounts are booked, or nothing is and the message says why."""

import base64
from datetime import date, datetime
from io import BytesIO

import openpyxl
from lxml import etree

from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tools import mute_logger

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

from ..hooks import repair_date_formats
from .test_camt import FIRST, camt, entry, statement

SHEET = "Date;Amount;Name\n05-09-2024;1.250,10;Zoë Müller\n06-09-2024;-12,95;Café\n"
AMOUNTS = [-12.95, 1250.1]
QUIET = (
    "odoo.addons.account_statement_import_camt.wizard.account_statement_import",
    "odoo.addons.account_statement_import_ofx.wizard.account_statement_import_ofx",
)


@tagged("post_install", "-at_install")
class TestOddFiles(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        eur = cls.env.ref("base.EUR")
        eur.active = True
        cls.company.currency_id = eur
        cls.bank = cls.company_data["default_journal_bank"]
        cls.bank.bank_account_id = cls.env["res.partner.bank"].create(
            {"acc_number": FIRST, "partner_id": cls.company.partner_id.id}
        )
        cls.mapping = cls.make_mapping()

    @classmethod
    def make_mapping(cls, **vals):
        return cls.env["account.statement.import.sheet.mapping"].create(
            {
                "name": "My bank",
                "timestamp_format": "%d-%m-%Y",
                "delimiter": "semicolon",
                "float_thousands_sep": "dot",
                "float_decimal_sep": "comma",
                "timestamp_column": "Date",
                "amount_column": "Amount",
                "description_column": "Name",
                **vals,
            }
        )

    def load(self, content, name="statement.csv", mapping=None):
        if isinstance(content, str):
            content = content.encode()
        wizard = (
            self.env["account.statement.import"]
            .with_context(journal_id=self.bank.id)
            .create(
                {
                    "statement_file": base64.b64encode(content),
                    "statement_filename": name,
                    "sheet_mapping_id": mapping and mapping.id,
                }
            )
        )
        found = wizard._import_file()["statement_ids"]
        return self.env["account.bank.statement"].browse(found).line_ids

    def refused(self, content, name="statement.csv", mapping=None):
        with self.assertRaises(UserError) as error, mute_logger(*QUIET):
            with self.cr.savepoint():
                self.load(content, name, mapping)
        text = str(error.exception)
        self.assertGreater(len(text), 15, "it says something")
        for word in ("Traceback", "NoneType", "codec", "object has"):
            self.assertNotIn(word, text)
        return text

    def test_every_encoding_and_line_end(self):
        number = 0
        for encoding in ("utf-8", "utf-8-sig", "windows-1252", "utf-16"):
            for end in ("\n", "\r\n", "\r"):
                number += 1
                text = SHEET.replace("-2024", f"-{2000 + number}").replace("\n", end)
                lines = self.load(text.encode(encoding), mapping=self.mapping)
                what = f"{encoding} {end!r}"
                self.assertEqual(sorted(lines.mapped("amount")), AMOUNTS, what)
                self.assertEqual(
                    set(lines.mapped("payment_ref")), {"Zoë Müller", "Café"}, what
                )

    def test_a_line_end_in_a_description(self):
        mapping = self.make_mapping(footer_lines_skip_count=1)
        text = SHEET.replace("Zoë Müller", '"Zoë\nMüller"') + "Total;1.237,15;\n"
        lines = self.load(text, mapping=mapping)
        self.assertEqual(sorted(lines.mapped("amount")), AMOUNTS)
        self.assertIn("Zoë Müller", lines.mapped("payment_ref"))

    def test_separators_that_do_not_fit(self):
        """OCA books 1234.56 as 123456 when the mapping knows no thousands"""
        for thousands in ("none", "dot"):
            mapping = self.make_mapping(float_thousands_sep=thousands)
            self.assertIn(
                "1234.56",
                self.refused(
                    "Date;Amount;Name\n05-09-2024;1234.56;A\n", mapping=mapping
                ),
            )
        mapping = self.make_mapping(float_thousands_sep="none", float_decimal_sep="dot")
        self.refused("Date;Amount;Name\n05-09-2024;1234,56;A\n", mapping=mapping)
        lines = self.load("Date;Amount;Name\n05-09-2024;1,234.56;A\n", mapping=mapping)
        self.assertEqual(lines.amount, 1234.56)

    def test_an_amount_that_is_none(self):
        """Never booked as 0, or as the digits that are in it"""
        good = "Date;Amount;Name\n05-09-2024;10,00;A\n"
        for bad in (";B", "abc;B", "1e3;B", "10,00 D;B", "--5,00;B", "12-34;B", "-;B"):
            text = self.refused(good + f"06-09-2024;{bad}\n", mapping=self.mapping)
            self.assertIn("Line 3:", text, bad)
        text = self.refused(good + "\n06-09-2024\n", mapping=self.mapping)
        self.assertRegex(text, "Line [34]: There is no amount")
        lines = self.load(good + "06-09-2024;0,00;B\n", mapping=self.mapping)
        self.assertEqual(sorted(lines.mapped("amount")), [0.0, 10.0])

    def test_what_the_message_says(self):
        for content in (b"", b"\n \n"):
            text = self.refused(content, mapping=self.mapping)
            self.assertIn("This file is empty.", text)
        for day in ("2024/09/05", "09-31-2024", "5 sep"):
            text = self.refused(
                f"Date;Amount;Name\n05-09-2024;1,00;A\n{day};10,00;A\n",
                mapping=self.mapping,
            )
            self.assertIn("Line 3:", text)
            self.assertIn(f"{day} does not fit the date format DD-MM-YYYY", text)
            self.assertNotIn("%", text)

    def test_a_file_that_is_no_statement(self):
        """Also on a journal with a mapping of its own"""
        self.bank.default_sheet_mapping_id = self.mapping
        for name, content in {
            "photo.pdf": b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n",
            "photo.csv": b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n",
            "photo.jpg": b"\xff\xd8\xff\xe0\0\x10JFIF",
            "photo.png": b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR",
            "page.xml": b"<html><body>Your session has expired</body></html>",
        }.items():
            for mapping in (self.mapping, None):
                text = self.refused(content, name, mapping)
                self.assertIn("not a bank statement", text, name)
                self.assertIn("CAMT.053", text)
                self.assertNotIn("mapping", text)
        lines = self.load(
            camt(statement(FIRST, "1", 0, 10, entry(10))), "a.xml", self.mapping
        )
        self.assertEqual(lines.mapped("amount"), [10.0])

    def test_which_files_have_a_mapping(self):
        view = "account_statement_import_file.account_statement_import_form"
        for name, shown, needed in (
            ("a.csv", True, True),
            ("A.XLSX", True, True),
            ("a.txt", True, False),
            ("a.xml", False, False),
            (False, False, False),
        ):
            wizard = self.env["account.statement.import"].new(
                {"statement_filename": name}
            )
            self.assertEqual(wizard.pan_can_have_mapping, shown, name)
            self.assertEqual(wizard.pan_needs_mapping, needed, name)
        arch = etree.fromstring(self.dialog(view))
        field = arch.find(".//group/field[@name='sheet_mapping_id']")
        self.assertEqual(field.get("string"), "Mapping")
        self.assertEqual(field.get("required"), "pan_needs_mapping")

    def dialog(self, view):
        view = self.env.ref(view)
        return self.env["account.statement.import"].get_view(view.id, "form")["arch"]

    def test_dates_as_people_write_them(self):
        for written, code in {
            "DD-MM-JJJJ": "%d-%m-%Y",
            "dd/mm/jj": "%d/%m/%y",
            "JJ/MM/AAAA": "%d/%m/%Y",
            "JJ.MM.AA": "%d.%m.%y",
            "YYYY-MM-DD": "%Y-%m-%d",
            "YYYYMMDD": "%Y%m%d",
            "D-M-JJJJ": "%d-%m-%Y",
            "DD-MM-YYYY HH:MM:SS": "%d-%m-%Y %H:%M:%S",
            "%d-%m-JJJJ": "%d-%m-%Y",
            "%m/%d/%y": "%m/%d/%y",
        }.items():
            self.mapping.timestamp_format = written
            self.assertEqual(self.mapping.timestamp_format, code, written)
        for wrong in ("date", "DD-MM", "MM-JJJJ"):
            with self.assertRaisesRegex(UserError, "DD-MM-YYYY"):
                self.mapping.timestamp_format = wrong
        self.mapping.timestamp_format = "%d-%m-%y %H:%M"
        self.assertEqual(self.mapping._pan_date_words(), "DD-MM-YY HH:MM")
        lines = self.load(
            SHEET, mapping=self.make_mapping(timestamp_format="DD-MM-JJJJ")
        )
        self.assertEqual(sorted(lines.mapped("amount")), AMOUNTS)

    def test_a_date_format_from_before(self):
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE account_statement_import_sheet_mapping "
            "SET timestamp_format = '%%d-%%m-JJJJ' WHERE id = %s",
            [self.mapping.id],
        )
        repair_date_formats(self.env.cr)
        self.env.invalidate_all()
        self.assertEqual(self.mapping.timestamp_format, "%d-%m-%Y")

    def test_another_separator(self):
        for delimiter, sign, found in (
            ("comma", ";", "semicolon"),
            ("semicolon", ",", "comma"),
            ("tab", ";", "semicolon"),
        ):
            mapping = self.make_mapping(delimiter=delimiter, name="Bank X")
            for quote in ("", '"'):
                rows = (("Date", "Amount", "Name"), ("05-09-2024", "1", "A"))
                text = self.refused(
                    "\n".join(
                        sign.join(f"{quote}{value}{quote}" for value in row)
                        for row in rows
                    ),
                    mapping=mapping,
                )
                self.assertRegex(text, f"{found} .* Bank X has {delimiter}")

    def test_in_the_books_in_words(self):
        """The date and the amount as everywhere on the screen"""
        self.load(SHEET, mapping=self.mapping)
        self.env["res.lang"]._activate_lang("nl_NL")
        self.env = self.env(context={**self.env.context, "lang": "nl_NL"})
        text = self.refused(SHEET, mapping=self.mapping)
        self.assertNotRegex(text, r"\d{4}-\d\d-\d\d")
        self.assertRegex(text, r"1\.250,10\s€")

    def test_upper_and_lower_case_for_debit(self):
        mapping = self.make_mapping(
            debit_credit_column="Side", debit_value="Af", credit_value="Bij"
        )
        text = "Date;Amount;Name;Side\n" + "".join(
            f"0{day}-09-2024;{day},00;A;{word}\n"
            for day, word in enumerate(("Af", "af", "AF", "Bij", "bij", "BIJ"), 1)
        )
        lines = self.load(text, mapping=mapping)
        self.assertEqual(sorted(lines.mapped("amount")), [-3, -2, -1, 4, 5, 6])

    def excel(self, *rows):
        book, content = openpyxl.Workbook(), BytesIO()
        for row in rows:
            book.active.append(row)
        book.save(content)
        return content.getvalue()

    def test_numbers_in_excel(self):
        """A number in a cell is that number, whatever separators the mapping has"""
        day = 0
        for thousands, decimal in (
            ("none", "comma"),
            ("dot", "comma"),
            ("comma", "dot"),
        ):
            day += 1
            mapping = self.make_mapping(
                float_thousands_sep=thousands, float_decimal_sep=decimal
            )
            lines = self.load(
                self.excel(
                    ["Date", "Amount", "Name"],
                    [datetime(2024, 9, day), 1234.5, "A"],
                    [date(2024, 9, day), -1000000, None],
                    [f"0{day}-09-2024", 0.07, "C"],
                ),
                "statement.xlsx",
                mapping,
            )
            self.assertEqual(sorted(lines.mapped("amount")), [-1000000, 0.07, 1234.5])
            self.assertNotIn("None", lines.mapped("payment_ref"))

    def test_debit_and_credit_words(self):
        mapping = self.make_mapping(
            debit_credit_column="Side", debit_value="Af", credit_value="Bij"
        )
        head = "Date;Amount;Name;Side\n"
        lines = self.load(
            head + "05-09-2024;10,00;A;Af\n05-09-2024;20,00;B;Bij\n", mapping=mapping
        )
        self.assertEqual(sorted(lines.mapped("amount")), [-10, 20])
        text = self.refused(head + "05-09-2024;10,00;A;Debit\n", mapping=mapping)
        self.assertIn("Debit", text)

    def test_received_and_paid_columns(self):
        mapping = self.make_mapping(
            amount_type="distinct_credit_debit",
            amount_column=False,
            amount_debit_column="In",
            amount_credit_column="Out",
        )
        lines = self.load(
            "Date;In;Out;Name\n05-09-2024;10,00;;A\n05-09-2024;;20,00;B\n",
            mapping=mapping,
        )
        self.assertEqual(sorted(lines.mapped("amount")), [-20, 10])

    def test_sheet_in_another_currency(self):
        mapping = self.make_mapping(currency_column="Currency")
        text = self.refused(
            "Date;Amount;Name;Currency\n05-09-2024;10,00;A;USD\n", mapping=mapping
        )
        self.assertIn("USD", text)

    def test_sheets_that_cannot_be_read(self):
        for content in (
            b"",
            b"\n\n",
            b"Date;Amount;Name\n",
            b"Day;Sum;Text\n05-09-2024;10,00;A\n",
            b"Date;Amount;Name\n2024/09/05;10,00;A\n",
            b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\0" * 600,
            b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n" + b"\0" * 50,
            b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR",
        ):
            for name in ("statement.csv", "statement.xlsx"):
                with self.subTest(content=content[:20], name=name):
                    self.refused(content, name, self.mapping)
        text = self.refused(b"Day;Sum\n05-09-2024;1\n", mapping=self.mapping)
        self.assertIn("Date", text)
        self.assertIn("Day, Sum", text)

    def test_files_of_another_kind(self):
        good = camt(statement(FIRST, "1", 0, 10, entry(10)))
        for name, content in {
            "empty.xml": "",
            "half.xml": good[: len(good) // 2],
            "page.xml": "<html><body>Your session has expired</body></html>",
            "payment.xml": '<?xml version="1.0"?><Document xmlns="urn:iso:std:iso:'
            '20022:tech:xsd:pain.001.001.03"><CstmrCdtTrfInitn/></Document>',
            "statement.sta": ":20:START\n:25:NL91ABNA0417164300 EUR\n:28C:1\n"
            ":60F:C240901EUR0,00\n:61:2409050905C10,00NTRFNONREF\n:62F:C240905EUR10,00",
            "statement.pdf": b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n",
            "statement.ofx": "OFXHEADER:100\n\n<OFX><BROKEN",
            "zero.zip": b"PK\x05\x06" + b"\0" * 18,
            "half.zip": b"PK\x03\x04" + b"\0" * 30,
        }.items():
            with self.subTest(name=name):
                text = self.refused(content, name)
                self.assertNotIn("module", text)
                if name in ("empty.xml", "page.xml", "statement.pdf", "payment.xml"):
                    self.assertRegex(
                        text, "CAMT.053, OFX, QIF, CSV,? or Excel", "What to download"
                    )

    def test_empty_on_the_screen(self):
        """The browser sends only the name of an empty file"""
        wizard = self.env["account.statement.import"].new(
            {"statement_filename": "bank.csv", "statement_file": False}
        )
        warning = wizard._onchange_statement_filename()["warning"]
        self.assertIn("This file is empty.", warning["message"])
        self.assertFalse(wizard.pan_needs_mapping)
        wizard.statement_file = base64.b64encode(b"Date")
        wizard.statement_filename = "bank.csv"
        self.assertFalse(wizard._onchange_statement_filename())

    def test_half_a_file(self):
        """Cut anywhere, also where every balance and some transactions are still whole"""
        for kind in ("camt.053.001.02", "camt.054.001.02"):
            good = camt(statement(FIRST, "1", 0, 30, entry(10), entry(20)))
            good = good.replace("camt.053.001.02", kind)
            for end in range(200, len(good) - 5, 41):
                with self.subTest(kind=kind, end=end):
                    text = self.refused(good[:end], "a.xml")
                    self.assertIn("damaged", text)

    def test_blanks_after_the_end(self):
        good = camt(statement(FIRST, "1", 0, 10, entry(10)))
        lines = self.load(good + " \r\n" * 200, "a.xml")
        self.assertEqual(lines.mapped("amount"), [10.0])

    def test_a_value_that_is_missing(self):
        good = camt(statement(FIRST, "1", 0, 10, entry(10)))
        self.refused(good.replace(">10.00<", "><"), "a.xml")

    def test_the_wrong_bank_account(self):
        text = self.refused(
            camt(statement("DE89370400440532013000", "1", 0, 10, entry(10))), "a.xml"
        )
        self.assertIn("DE89370400440532013000", text)

    def test_the_wrong_currency(self):
        text = self.refused(
            camt(statement(FIRST, "1", 0, 10, entry(10))).replace("EUR", "USD"), "a.xml"
        )
        self.assertIn("USD", text)

    def test_a_file_that_eats_memory(self):
        """Entities that unfold to gigabytes, and a file from the server"""
        bomb = '<!DOCTYPE x [<!ENTITY a "aaaaaaaaaa">' + "".join(
            f'<!ENTITY {new} "{f"&{old};" * 10}">'
            for old, new in zip("abcdefghi", "bcdefghij", strict=True)
        )
        good = camt(statement(FIRST, "1", 0, 10, entry(10)))
        head, body = good.split("?>", 1)
        self.refused(f"{head}?>{bomb}]>{body.replace('<Id>1<', '<Id>&j;<')}", "a.xml")
        own = '<!DOCTYPE x [<!ENTITY a SYSTEM "file:///etc/hostname">]>'
        try:
            lines = self.load(
                f"{head}?>{own}{body.replace('<Id>1<', '<Id>&a;<')}", "a.xml"
            )
        except UserError:
            return
        with open("/etc/hostname") as hostname:
            self.assertNotIn(hostname.read().strip(), lines.statement_id.name or "")
