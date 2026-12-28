# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

import io
import zipfile
from decimal import Decimal

import openpyxl

from odoo.tests import TransactionCase, tagged

from ..wizards.account_number import (
    clean_number,
    is_iban,
    is_same_account,
    without_currency,
)
from .which_journal import (
    AMOUNTS,
    DIFFERENT,
    FIRST,
    MORE,
    NO_NUMBER,
    NOT_HERE,
    SECOND,
    AccountField,
    WhichJournalCommon,
)

DUTCH = "NL91ABNA0417164300"
MIXED = "has no account number, and the others have one"
WHICH = "does not say which bank account"


def zipped(**files):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        for name, content in files.items():
            archive.writestr(name.replace("_", "."), content)
    return out.getvalue()


def camt_statement(account, currency="EUR", ident="S1", amounts=AMOUNTS):
    number = ""
    if account is not None:
        number = f"<Id><Othr><Id>{account}</Id></Othr></Id>"
    entries = "".join(
        f'<Ntry><Amt Ccy="{currency}">{amount.lstrip("-")}</Amt><CdtDbtInd>'
        f"{'DBIT' if amount.startswith('-') else 'CRDT'}</CdtDbtInd><Sts>BOOK</Sts>"
        f"<BookgDt><Dt>2024-09-10</Dt></BookgDt><NtryDtls><TxDtls><RmtInf><Ustrd>"
        f"{ident} {nr}</Ustrd></RmtInf></TxDtls></NtryDtls></Ntry>"
        for nr, amount in enumerate(amounts)
    )
    balances = "".join(
        f"<Bal><Tp><CdOrPrtry><Cd>{code}</Cd></CdOrPrtry></Tp>"
        f'<Amt Ccy="{currency}">{amount:.2f}</Amt><CdtDbtInd>CRDT</CdtDbtInd>'
        "<Dt><Dt>2024-09-10</Dt></Dt></Bal>"
        for code, amount in (("OPBD", 0), ("CLBD", sum(map(Decimal, amounts))))
    )
    return (
        f"<Stmt><Id>{ident}</Id><Acct>{number}<Ccy>{currency}</Ccy></Acct>"
        f"{balances}{entries}</Stmt>"
    )


def camt(*statements):
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.02">'
        f"<BkToCstmrStmt><GrpHdr><MsgId>T</MsgId></GrpHdr>{''.join(statements)}"
        "</BkToCstmrStmt></Document>"
    )


def ofx_account(account, currency="EUR", ident="S1", amounts=AMOUNTS):
    number = "" if account is None else f"<ACCTID>{account}"
    lines = "".join(
        f"<STMTTRN><TRNTYPE>OTHER<DTPOSTED>20240910<TRNAMT>{amount}"
        f"<FITID>{ident}-{nr}<NAME>{ident} {nr}</STMTTRN>"
        for nr, amount in enumerate(amounts)
    )
    return (
        "<STMTTRNRS><TRNUID>1<STATUS><CODE>0<SEVERITY>INFO</STATUS><STMTRS>"
        f"<CURDEF>{currency}<BANKACCTFROM><BANKID>1{number}<ACCTTYPE>CHECKING"
        "</BANKACCTFROM><BANKTRANLIST><DTSTART>20240901<DTEND>20240910"
        f"{lines}</BANKTRANLIST><LEDGERBAL><BALAMT>{sum(map(Decimal, amounts))}"
        "<DTASOF>20240910</LEDGERBAL></STMTRS></STMTTRNRS>"
    )


def ofx(*accounts):
    return (
        "OFXHEADER:100\nDATA:OFXSGML\nVERSION:102\nSECURITY:NONE\nENCODING:USASCII\n"
        "CHARSET:1252\nCOMPRESSION:NONE\nOLDFILEUID:NONE\nNEWFILEUID:NONE\n\n"
        "<OFX><SIGNONMSGSRSV1><SONRS><STATUS><CODE>0<SEVERITY>INFO</STATUS>"
        "<DTSERVER>20240911<LANGUAGE>ENG</SONRS></SIGNONMSGSRSV1><BANKMSGSRSV1>"
        f"{''.join(accounts)}</BANKMSGSRSV1></OFX>"
    )


class NationalNumbers:
    """What worked before with files that have no IBAN: whole numbers only"""

    def test_numbers_that_are_no_iban(self):
        self.check(self.make("539007547034"), None, self.right)
        self.check(self.make("539-0075470-34"), None, self.right)
        self.check(self.make("539007547034"), self.other, DIFFERENT)
        self.give(self.right, DUTCH)
        for number in ("0417164300", "ABNA0417164300", f"{DUTCH}EUR", f"{DUTCH} EUR"):
            with self.subTest(number=number):
                self.check(self.make(number), None, self.right)
        for number in ("417164300", "4300", f"{DUTCH}USD", f"{DUTCH}E", "0417164301"):
            with self.subTest(number=number):
                self.check(self.make(number), None, NOT_HERE)
        # The journal has the currency in its number
        self.give(self.right, f"{DUTCH}EUR")
        self.check(self.make(DUTCH), None, self.right)
        self.check(self.make("0417164300"), None, self.right)

    def test_a_dutch_number_at_two_banks(self):
        self.give(self.right, DUTCH)
        twin = self.journal("Twin", self.company, "NL61INGB0417164300")
        self.check(self.make("0417164300"), None, MORE)
        self.check(self.make("0417164300"), twin, twin)
        self.check(self.make(DUTCH), None, self.right)


class MixedFiles:
    def join(self, *statements):
        raise NotImplementedError

    def one(self, *args, **kwargs):
        raise NotImplementedError

    def test_one_statement_without_a_number(self):
        for bare in (None, "-", "NOTPROVIDED"):
            known = self.one(FIRST, ident="KNOWN")
            nobody = self.one(bare, ident="NOBODY")
            unknown = self.one("BE43000000000101", ident="UNKNOWN")
            for data in (
                self.join(known, nobody),
                self.join(nobody, known),
                self.join(unknown, nobody),
            ):
                for card in (None, self.right, self.other):
                    with self.subTest(bare=bare, card=card and card.name):
                        text = self.check(data, card, MIXED)
                        self.assertNotIn("KNOWN", text.replace("UNKNOWN", ""))
                        if self.FILE == "statement.xml":
                            self.assertIn("NOBODY", text)
        # In a zip that file is named, and a file of its own is on the chosen journal
        text = self.check(
            zipped(a_xml=self.join(known, nobody)), self.right, MIXED, name="all.zip"
        )
        self.assertIn("a.xml", text)
        apart = zipped(a_xml=self.join(known), b_xml=self.join(nobody))
        self.check(apart, None, NO_NUMBER, name="all.zip", halfway=True)

    def test_all_without_a_number(self):
        data = self.join(self.one(None, ident="A"), self.one("-", ident="B"))
        self.check(data, None, NO_NUMBER)
        self.check(data, self.other, self.other, times=2)


@tagged("post_install", "-at_install")
class TestWhichJournalCamt(
    AccountField, NationalNumbers, MixedFiles, WhichJournalCommon
):
    FILE = "statement.xml"
    join = staticmethod(camt)
    one = staticmethod(camt_statement)

    def make(self, account, **options):
        return camt(camt_statement(account, **options))

    def test_a_statement_without_transactions_is_not_mixed(self):
        data = camt(camt_statement(None, amounts=()), camt_statement(FIRST))
        self.check(data, None, self.right)

    def test_one_file_in_a_zip_without_a_number(self):
        data = zipped(
            a_xml=camt(camt_statement(FIRST, ident="A")),
            b_xml=camt(camt_statement(None, ident="B")),
        )
        self.check(data, self.right, self.right, times=2, name="all.zip")
        self.check(data, self.other, DIFFERENT, name="all.zip")


@tagged("post_install", "-at_install")
class TestWhichJournalOfx(
    AccountField, NationalNumbers, MixedFiles, WhichJournalCommon
):
    FILE = "statement.ofx"
    join = staticmethod(ofx)
    one = staticmethod(ofx_account)

    def make(self, account, **options):
        return ofx(ofx_account(account, **options))


class SheetFiles:
    """A sheet has no account number: only the journal that was chosen"""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.mapping = cls.env["account.statement.import.sheet.mapping"].create(
            {
                "name": "My bank",
                "timestamp_format": "%d-%m-%Y",
                "delimiter": "semicolon",
                "float_thousands_sep": "none",
                "float_decimal_sep": "dot",
                "timestamp_column": "Date",
                "amount_column": "Amount",
                "description_column": "Name",
            }
        )

    def wizard_vals(self):
        return {"sheet_mapping_id": self.mapping.id}

    def rows(self):
        return [
            ("Date", "Amount", "Name"),
            *(("10-09-2024", amount, f"Row {n}") for n, amount in enumerate(AMOUNTS)),
        ]

    def test_from_the_menu(self):
        self.check(self.make(), None, WHICH)
        # One journal is no reason to take that one
        self.other.active = False
        self.check(self.make(), None, WHICH)
        self.right.currency_id = self.usd
        self.check(self.make(), None, WHICH)
        self.check(self.make(), self.other, WHICH)  # archived

    def test_from_a_card(self):
        self.check(self.make(), self.right, self.right)
        self.check(self.make(), self.other, self.other)
        for number in ("-", "7034", "BE", None):
            with self.subTest(number=number):
                journal = self.journal("Odd", self.company, number)
                self.check(self.make(), journal, journal)
                journal.unlink()

    def test_the_same_number_on_more_journals(self):
        twin = self.journal("Twin", self.company, FIRST)
        dollars = self.journal("Dollars", self.company, FIRST, self.usd)
        there = self.journal("There", self.other_company, FIRST)
        for journal in (self.right, twin, dollars, there):
            with self.subTest(journal=journal.name):
                self.check(self.make(), journal, journal)


@tagged("post_install", "-at_install")
class TestWhichJournalCsv(SheetFiles, WhichJournalCommon):
    FILE = "statement.csv"

    def make(self):
        return "\n".join(";".join(row) for row in self.rows())


@tagged("post_install", "-at_install")
class TestWhichJournalXlsx(SheetFiles, WhichJournalCommon):
    FILE = "statement.xlsx"

    def make(self):
        book, out = openpyxl.Workbook(), io.BytesIO()
        for row in self.rows():
            book.active.append(row)
        book.save(out)
        return out.getvalue()


@tagged("post_install", "-at_install")
class TestAccountNumber(TransactionCase):
    def test_same_account(self):
        """The IBANs are the examples of the registry, and two with only a right check"""
        for iban in (FIRST, SECOND, DUTCH, "DE89370400440532013000"):
            self.assertTrue(is_iban(iban))
        for wrong in ("", "7034", "BE69539007547034", "NL91ABNA0417164301", "É" * 16):
            self.assertFalse(is_iban(wrong))
        for number, own, same in (
            ("539007547034", FIRST, True),
            # An IBAN with a right check, and the Belgian number in it has a wrong one
            ("539007547035", "BE41539007547035", False),
            ("539007547034", "NL11111539007547034", False),
            ("9007547034", FIRST, False),
            ("0417164300", DUTCH, True),
            ("0417164300", DUTCH.replace("91", "92"), False),
            ("417164300", DUTCH, False),
            ("370400440532013000", "DE89370400440532013000", True),
            ("0532013000", "DE89370400440532013000", False),
            (FIRST, "539007547034", False),
        ):
            with self.subTest(number=number, own=own):
                self.assertEqual(is_same_account(number, own), same)
        self.assertTrue(is_iban("BE41539007547035"))

    def test_clean(self):
        for nothing in (None, False, "", " ", "-", "_", "%", "NOTPROVIDED"):
            self.assertEqual(clean_number(nothing), "")
        self.assertEqual(clean_number("be68 5390-0754_7034"), FIRST)

    def test_currency_after_the_number(self):
        self.assertEqual(without_currency(f"{DUTCH}EUR", "eur"), DUTCH)
        self.assertEqual(without_currency(f"{DUTCH}EUR", "USD"), f"{DUTCH}EUR")
        self.assertEqual(without_currency("123EUR", "EUR"), "123EUR")
        self.assertEqual(without_currency(DUTCH, None), DUTCH)
