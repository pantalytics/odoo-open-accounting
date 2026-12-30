# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""CAMT files: every amount on the right account, once."""

import base64
import hashlib
import io
import zipfile
from datetime import date

from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import new_test_user, tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

FIRST, SECOND = "NL91ABNA0417164300", "NL20INGB0001234567"
DAY = "2024-09-10"


def detail(amount=None, ref=None, text=None, currency="EUR"):
    """One TxDtls; the amount is left out by some banks."""
    out = f"<Refs><EndToEndId>{ref}</EndToEndId></Refs>" if ref else ""
    if amount is not None:
        out += f'<AmtDtls><TxAmt><Amt Ccy="{currency}">{amount}</Amt></TxAmt></AmtDtls>'
    if text:
        out += f"<RmtInf><Ustrd>{text}</Ustrd></RmtInf>"
    return f"<TxDtls>{out}</TxDtls>"


def entry(amount, *details, status="BOOK", day=DAY, extra=""):
    kind = "DBIT" if amount < 0 else "CRDT"
    return (
        f'<Ntry><Amt Ccy="EUR">{abs(amount):.2f}</Amt><CdtDbtInd>{kind}</CdtDbtInd>'
        f"<Sts>{status}</Sts><BookgDt><Dt>{day}</Dt></BookgDt>"
        f"<NtryDtls>{''.join(details)}</NtryDtls>{extra}</Ntry>"
    )


def statement(iban, name, start, end, *entries):
    balances = "".join(
        f"<Bal><Tp><CdOrPrtry><Cd>{code}</Cd></CdOrPrtry></Tp>"
        f'<Amt Ccy="EUR">{amount:.2f}</Amt><CdtDbtInd>CRDT</CdtDbtInd>'
        f"<Dt><Dt>{DAY}</Dt></Dt></Bal>"
        for code, amount in (("OPBD", start), ("CLBD", end))
    )
    return (
        f"<Stmt><Id>{name}</Id><Acct><Id><IBAN>{iban}</IBAN></Id><Ccy>EUR</Ccy></Acct>"
        f"{balances}{''.join(entries)}</Stmt>"
    )


def camt(*statements):
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.02">'
        f"<BkToCstmrStmt><GrpHdr><MsgId>T</MsgId></GrpHdr>{''.join(statements)}"
        "</BkToCstmrStmt></Document>"
    )


@tagged("post_install", "-at_install")
class TestCamt(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        eur = cls.env.ref("base.EUR")
        eur.active = True
        cls.company.currency_id = eur
        cls.first = cls.company_data["default_journal_bank"]
        cls.second = cls.first.copy({"name": "Second bank"})
        for journal, iban in ((cls.first, FIRST), (cls.second, SECOND)):
            journal.bank_account_id = cls.env["res.partner.bank"].create(
                {"acc_number": iban, "partner_id": cls.company.partner_id.id}
            )
        cls.bookkeeper = new_test_user(
            cls.env,
            login="pan_camt",
            groups="base.group_user,account.group_account_user",
            company_id=cls.company.id,
            company_ids=[Command.set(cls.company.ids)],
        )

    def load(self, data, name="statement.xml", **context):
        """The new transactions, and what the bookkeeper is told."""
        data = data if isinstance(data, bytes) else data.encode()
        wizard = (
            self.env["account.statement.import"]
            .with_user(self.bookkeeper)
            .with_company(self.company)
            .with_context(**context)
            .create(
                {"statement_file": base64.b64encode(data), "statement_filename": name}
            )
        )
        result = wizard._import_file()
        found = self.env["account.bank.statement"].browse(result["statement_ids"])
        return found.line_ids, result["notifications"]

    def booked(self, journal):
        return sorted(
            self.env["account.bank.statement.line"]
            .search([("journal_id", "=", journal.id)])
            .mapped("amount")
        )

    # Two accounts --------------------------------------------------------------

    def test_two_accounts_in_a_file(self):
        self.load(
            camt(
                statement(FIRST, "A", 0, 10, entry(10, detail(text="one"))),
                statement(SECOND, "B", 0, 20, entry(20, detail(text="two"))),
                statement(FIRST, "C", 10, 15, entry(5, detail(text="three"))),
            )
        )
        self.assertEqual(self.booked(self.first), [5.0, 10.0])
        self.assertEqual(self.booked(self.second), [20.0])

    def test_two_accounts_in_a_zip(self):
        file = io.BytesIO()
        with zipfile.ZipFile(file, "w") as archive:
            for iban, amount in ((FIRST, 10), (SECOND, 20)):
                archive.writestr(
                    f"{iban}.xml",
                    camt(
                        statement(
                            iban, iban, 0, amount, entry(amount, detail(text="x"))
                        )
                    ),
                )
        self.load(file.getvalue(), "statements.zip")
        self.assertEqual(self.booked(self.first), [10.0])
        self.assertEqual(self.booked(self.second), [20.0])

    def test_other_files_in_a_zip(self):
        file = io.BytesIO()
        with zipfile.ZipFile(file, "w") as archive:
            archive.writestr("__MACOSX/._september.xml", b"\x00\x05\x16\x07")
            archive.writestr(".DS_Store", b"\x00\x00\x00\x01Bud1")
            archive.writestr("september.pdf", b"%PDF-1.4")
            archive.writestr("september.xml", self.one())
        lines, told = self.load(file.getvalue(), "statements.zip")
        self.assertEqual(lines.mapped("amount"), [10.0])
        self.assertIn("september.pdf", "".join(told))

    def test_a_zip_with_a_statement_that_cannot_be_read(self):
        """Not skipped: there can be money in it."""
        for name in ("october.xml", "october.csv"):
            file = io.BytesIO()
            with zipfile.ZipFile(file, "w") as archive:
                archive.writestr("september.xml", self.one())
                archive.writestr(name, "no statement")
            with self.assertRaisesRegex(UserError, name), self.env.cr.savepoint():
                self.load(file.getvalue(), "statements.zip")
        self.assertFalse(self.booked(self.first))

    def test_a_zip_without_statements(self):
        file = io.BytesIO()
        with zipfile.ZipFile(file, "w") as archive:
            archive.writestr("september.pdf", b"%PDF-1.4")
        with self.assertRaisesRegex(UserError, "september.pdf"):
            self.load(file.getvalue(), "statements.zip")

    def test_two_accounts_from_one_journal(self):
        """Started on a journal: the other account does not end up there."""
        data = camt(
            statement(FIRST, "A", 0, 10, entry(10, detail(text="one"))),
            statement(SECOND, "B", 0, 20, entry(20, detail(text="two"))),
        )
        with self.assertRaisesRegex(UserError, "different from the selected journal"):
            self.load(data, journal_id=self.first.id)

    # Amounts -------------------------------------------------------------------

    def amounts(self, *entries, end):
        lines, _told = self.load(camt(statement(FIRST, "A", 0, end, *entries)))
        self.assertTrue(lines.statement_id.is_valid)
        return sorted(lines.mapped("amount"))

    def test_batch_with_amounts(self):
        self.assertEqual(
            self.amounts(
                entry(1000, detail(400, text="a"), detail(600, text="b")), end=1000
            ),
            [400.0, 600.0],
        )

    def test_batch_without_amounts(self):
        """The bank moved 1000 once."""
        data = camt(
            statement(
                FIRST,
                "A",
                0,
                1000,
                entry(1000, detail(text="first"), detail(text="second")),
            )
        )
        line, told = self.load(data)
        self.assertEqual(line.amount, 1000.0)
        self.assertEqual(line.payment_ref, "first, second")
        self.assertIn("one transaction", "".join(told))
        self.assertIn("1000.0 (2 payments)", "".join(told))

    def test_batch_with_one_amount_missing(self):
        self.assertEqual(
            self.amounts(
                entry(1000, detail(400, text="a"), detail(text="b")), end=1000
            ),
            [1000.0],
        )

    def test_amount_in_another_currency(self):
        """90 euros came in for an invoice of 100 dollars."""
        self.assertEqual(
            self.amounts(entry(90, detail(100, text="a", currency="USD")), end=90),
            [90.0],
        )

    def test_not_booked_yet(self):
        self.assertEqual(
            self.amounts(
                entry(10, detail(text="a")),
                entry(99, detail(text="b"), status="PDNG"),
                end=10,
            ),
            [10.0],
        )

    def test_statement_that_does_not_add_up(self):
        data = camt(statement(FIRST, "A", 0, 25, entry(10, detail(text="one"))))
        with self.assertRaisesRegex(UserError, "does not add up"):
            self.load(data)
        self.assertFalse(self.booked(self.first))

    # Once ----------------------------------------------------------------------

    def one(self, name="A", ref="REF-1", amount=10, text="Order 7"):
        return camt(
            statement(FIRST, name, 0, amount, entry(amount, detail(ref=ref, text=text)))
        )

    def test_another_statement_name(self):
        self.load(self.one("A"))
        with self.assertRaises(UserError):
            self.load(self.one("B"))
        self.assertEqual(self.booked(self.first), [10.0])

    def test_another_language(self):
        """The narration has translated labels in it."""
        self.load(self.one())
        line = self.env["account.bank.statement.line"].search(
            [("journal_id", "=", self.first.id)]
        )
        old = line.unique_import_id
        parser = self.env.registry["account.statement.import.camt.parser"]
        generate = parser.generate_narration

        def dutch(this, transaction):
            generate(this, transaction)
            transaction["narration"] = transaction["narration"].replace("Ref", "Kenm")

        self.patch(parser, "generate_narration", dutch)
        with self.assertRaises(UserError):
            self.load(self.one())
        self.assertEqual(line.unique_import_id, old)

    def by_hand(self, text):
        return self.env["account.bank.statement.line"].create(
            {
                "journal_id": self.first.id,
                "date": DAY,
                "payment_ref": text,
                "ref": "REF-1",
                "amount": 10.0,
            }
        )

    def test_transactions_from_before_the_install(self):
        """Loaded by the version before: the same words, and no import id."""
        self.load(self.one())
        line = self.env["account.bank.statement.line"].search(
            [("journal_id", "=", self.first.id)]
        )
        line.unique_import_id = False
        with self.assertRaisesRegex(UserError, "Order 7"):
            self.load(self.one("B"))
        self.assertEqual(self.booked(self.first), [10.0])

    def test_same_reference_and_other_words(self):
        """Typed by hand, or another customer with the same reference: nobody can tell,
        so book it and say so."""
        self.by_hand("typed another way")
        lines, told = self.load(self.one())
        self.assertEqual(lines.mapped("amount"), [10.0])
        self.assertIn("Order 7", "".join(told))
        self.assertIn("check these", "".join(told))
        self.assertEqual(self.booked(self.first), [10.0, 10.0])

    # An end-to-end id is what the payer made of it, and a batch has one for all.

    def payer(self, name, iban, servicer=""):
        """Every payer writes Invoice as the reference, for the same amount and day."""
        out = detail(ref="INVOICE", text="Invoice")
        party = (
            f"<RltdPties><Dbtr><Nm>{name}</Nm></Dbtr><DbtrAcct><Id><IBAN>{iban}</IBAN>"
            "</Id></DbtrAcct></RltdPties>"
        )
        out = out.replace("<RmtInf>", party + "<RmtInf>")
        if servicer:
            out = out.replace("<Refs>", f"<Refs><AcctSvcrRef>{servicer}</AcctSvcrRef>")
        return entry(25, out)

    def second_payer(self, first, second):
        self.load(camt(statement(FIRST, "A", 0, 25, first)))
        lines, told = self.load(camt(statement(FIRST, "B", 25, 50, second)))
        self.assertEqual(lines.mapped("amount"), [25.0])
        self.assertIn("check these", "".join(told))
        self.assertEqual(self.booked(self.first), [25.0, 25.0])

    def test_two_payers_with_one_reference(self):
        self.second_payer(self.payer("Ann", SECOND), self.payer("Bob", FIRST))

    def test_two_names_on_one_account(self):
        self.second_payer(self.payer("Ann", SECOND), self.payer("Bob", SECOND))

    def test_two_payments_of_one_payer(self):
        """The bank numbers them, so they are two."""
        self.second_payer(
            self.payer("Ann", SECOND, "BANK-1"), self.payer("Ann", SECOND, "BANK-2")
        )

    def test_payers_without_a_name_or_words(self):
        """Only a reference in common, and the bank's own number apart."""
        self.second_payer(
            entry(25, detail(ref="BATCH"), extra="<AddtlNtryInf>N1</AddtlNtryInf>"),
            entry(25, detail(ref="BATCH"), extra="<AddtlNtryInf>N2</AddtlNtryInf>"),
        )

    def test_what_is_ignored_is_named(self):
        self.load(self.one("A"))
        old = entry(10, detail(ref="REF-1", text="Order 7"))
        new = entry(5, detail(ref="REF-2", text="Order 8"))
        lines, told = self.load(camt(statement(FIRST, "B", 0, 15, old, new)))
        self.assertEqual(lines.mapped("amount"), [5.0])
        self.assertIn("Order 7", "".join(told))
        self.assertNotIn("Order 8", "".join(told))

    def test_import_id_of_the_last_version(self):
        """Its hash had the narration in it."""
        data = self.one(ref="NOTPROVIDED")
        parser = self.env["account.statement.import.camt.parser"]
        old = parser.parse(data.encode())[2][0]["transactions"][0]
        self.load(data)
        line = self.env["account.bank.statement.line"].search(
            [("journal_id", "=", self.first.id)]
        )
        text = "|".join(
            str(value or "")
            for value in (
                "A",
                old.get("date"),
                old.get("amount"),
                old.get("payment_ref"),
                old.get("ref"),
                old.get("account_number"),
                old.get("narration"),
            )
        )
        digest = hashlib.sha256(f"{text}|1".encode()).hexdigest()
        line.unique_import_id = f"{self.first.id}-{digest}"
        line.payment_ref = "Changed by hand"
        with self.assertRaises(UserError):
            self.load(data)
        self.assertEqual(self.booked(self.first), [10.0])

    def test_two_equal_transactions(self):
        same = entry(10, detail(ref="REF-1", text="Ticket"))
        data = camt(statement(FIRST, "A", 0, 20, same, same))
        lines, told = self.load(data)
        self.assertEqual(lines.mapped("amount"), [10.0, 10.0])
        self.assertFalse(told)
        with self.assertRaises(UserError):
            self.load(camt(statement(FIRST, "B", 0, 20, same, same)))
        self.assertEqual(self.booked(self.first), [10.0, 10.0])

    def test_equal_without_a_reference(self):
        """Nobody can tell whether it is the same one: book it, and say so."""
        self.load(self.one("A", "NOTPROVIDED"))
        lines, told = self.load(self.one("B", "NOTPROVIDED"))
        self.assertEqual(lines.mapped("amount"), [10.0])
        self.assertIn("Order 7", "".join(told))
        self.assertEqual(lines.date, date(2024, 9, 10))
        with self.assertRaises(UserError):
            self.load(self.one("B", "NOTPROVIDED"))
        self.assertEqual(self.booked(self.first), [10.0, 10.0])

    def test_same_period_after_a_sheet(self):
        """The bank's words differ per kind of file."""
        for day in range(1, 5):
            self.env["account.bank.statement.line"].create(
                {
                    "journal_id": self.first.id,
                    "date": f"2024-09-0{day}",
                    "payment_ref": f"From a sheet {day}",
                    "amount": 10.0 * day,
                }
            )
        entries = [
            entry(10 * day, detail(ref=f"R{day}", text="CAMT"), day=f"2024-09-0{day}")
            for day in range(1, 5)
        ]
        lines, told = self.load(camt(statement(FIRST, "A", 0, 100, *entries)))
        self.assertEqual(len(lines), 4)
        self.assertEqual(len(told), 1)
        self.assertIn("4 of the 4 transactions", told[0])

    def test_two_statements_of_a_day_in_one_file(self):
        """One import: the bank says that these are two."""
        lines, told = self.load(
            camt(
                statement(FIRST, "A", 0, 10, entry(10, detail(ref="R1", text="Ann"))),
                statement(FIRST, "B", 10, 20, entry(10, detail(ref="R2", text="Bob"))),
            )
        )
        self.assertEqual(len(lines), 2)
        self.assertFalse(told)
