# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""CODA files, as the bookkeeper: the same as with any other bank file."""

import io
import zipfile
from datetime import date

from lxml import etree

from odoo.tests import tagged

from .coda import DUTCH, FIRST, GERMAN, PAYER, SECOND, coda, move
from .common import CodaCommon


@tagged("post_install", "-at_install")
class TestCoda(CodaCommon):
    # The screen ------------------------------------------------------------------

    def test_the_same_screen(self):
        """It is on the list of formats, and brings no menu and no button"""
        view = self.env["account.statement.import"].get_view(
            self.env.ref(
                "account_statement_import_file.account_statement_import_form"
            ).id
        )
        formats = etree.fromstring(view["arch"]).xpath(
            "//ul[@id='statement_format']/li/text()"
        )
        self.assertEqual(sum(".coda" in text for text in formats), 1, formats)
        self.assertGreater(len(formats), 1)
        made = self.env["ir.model.data"].search(
            [
                (
                    "module",
                    "in",
                    ("pan_l10n_be_coda", "account_statement_import_coda"),
                ),
                ("model", "in", ("ir.ui.menu", "ir.actions.act_window")),
            ]
        )
        self.assertFalse(made)
        self.assertIn(
            "coda", self.first._get_bank_statements_available_import_formats()
        )

    def test_the_button(self):
        """From the dashboard, with a mapping for sheets on the journal"""
        self.first.default_sheet_mapping_id = self.env[
            "account.statement.import.sheet.mapping"
        ].create(
            {
                "name": "Sheet",
                "timestamp_format": "%d-%m-%Y",
                "timestamp_column": "Date",
                "amount_column": "Amount",
            }
        )
        wizard = self.wizard(coda(moves=[move(10, "one")]), journal_id=self.first.id)
        self.assertTrue(wizard.sheet_mapping_id)
        wizard.import_file_and_reconcile_button()
        self.assertEqual(self.booked(self.first), [10.0])

    # Once ------------------------------------------------------------------------

    def test_the_same_file_twice(self):
        data = coda(moves=[move(10, "one"), move(-3, "two")])
        self.load_all(data)
        self.assertIn("two", self.refused(data))
        self.assertIn("two", self.refused(data.replace("\n", "\r\n"), "again.cod"))
        # A duplicate from the bank has a D in the header
        again = data.replace("05        ", "05D       ", 1)
        self.assertNotEqual(again, data)
        self.assertIn("in the books already", self.refused(again))

    def test_files_that_overlap(self):
        """Two days, then the week: other numbers, dates and places in the file"""
        first = move(10, "one", ref="REF-A")
        second = move(10, "two", ref="REF-B", day="110924")
        third = move(-4, "three", ref="REF-C", day="120924")
        self.load_all(coda(moves=[first]))
        self.load_all(
            coda(moves=[second], start=10, number="002", paper="002", new_day="110924")
        )
        lines, told = self.load(
            coda(
                moves=[third, first, second],
                number="003",
                paper="003",
                new_day="120924",
            )
        )
        self.assertEqual(lines.mapped("amount"), [-4.0])
        self.assertIn("one", "".join(told))
        self.assertIn("two", "".join(told))
        self.assertNotIn("three", "".join(told))
        self.assertEqual(self.booked(self.first), [-4.0, 10.0, 10.0])
        self.assertEqual(lines.statement_id.balance_end_real, 16.0)

    def test_equal_transactions(self):
        """In one file they are two. In the next one without a reference nobody can tell:
        book it and say so."""
        for ref in ("", "0" * 21):
            with self.subTest(ref=ref), self.cr.savepoint() as savepoint:
                ticket = move(-2, "Ticket", ref=ref)
                data = coda(moves=[ticket, ticket])
                lines, told = self.load_all(data)
                self.assertEqual(lines.mapped("amount"), [-2.0, -2.0])
                self.assertFalse(told)
                self.refused(data)
                lines, told = self.load(
                    coda(moves=[ticket], start=-4, number="002", paper="002")
                )
                self.assertEqual(lines.mapped("amount"), [-2.0])
                self.assertIn("check these", "".join(told))
                savepoint.rollback()

    def test_after_another_kind_of_file(self):
        for day in range(1, 5):
            self.env["account.bank.statement.line"].create(
                {
                    "journal_id": self.first.id,
                    "date": f"2024-09-0{day}",
                    "payment_ref": f"From a sheet {day}",
                    "amount": 10.0 * day,
                }
            )
        moves = [move(10 * day, "CODA", day=f"0{day}0924") for day in range(1, 5)]
        lines, told = self.load_all(coda(moves=moves))
        self.assertEqual(len(lines), 4)
        self.assertIn("4 of the 4 transactions", "".join(told))

    # Which account ---------------------------------------------------------------

    def test_another_account(self):
        text = self.refused(coda("BE21000000000303", moves=[move(10, "one")]))
        self.assertIn("BE21000000000303", text)

    def test_another_journal(self):
        text = self.refused(coda(moves=[move(10, "one")]), journal_id=self.second.id)
        self.assertIn("different from the selected journal", text)

    def test_another_currency(self):
        text = self.refused(coda(moves=[move(10, "one")], currency="USD"))
        self.assertIn("USD", text)

    def test_belgian_account_without_iban(self):
        for number in (FIRST, "BE68 5390 0754 7034"):
            with self.subTest(number=number), self.cr.savepoint() as savepoint:
                self.first.bank_account_id.acc_number = number
                lines, _told = self.load_all(
                    coda("539007547034", moves=[move(10, "one")], structure="0")
                )
                self.assertEqual(lines.journal_id, self.first)
                savepoint.rollback()

    def test_foreign_accounts(self):
        """An IBAN, and a number that is none"""
        self.set_account(self.first, GERMAN)
        self.set_account(self.second, "12-3456789-01")
        lines, _told = self.load_all(coda(GERMAN, moves=[move(10, "one")]))
        self.assertEqual(lines.journal_id, self.first)
        lines, _told = self.load_all(
            coda("12345678901", moves=[move(20, "two")], structure="1")
        )
        self.assertEqual(lines.journal_id, self.second)

    def test_several_statements_and_accounts(self):
        """As the bank sends them: one physical file"""
        text = (
            coda(FIRST, 100, [move(10, "one")], last=False)
            + coda(SECOND, -50, [move(20, "two")], last=False)
            + coda(FIRST, 110, [], last=False, number="002", paper="002", empty=True)
            + coda(FIRST, 110, [move(-5, "three")], number="003", paper="003")
        )
        self.load_all(text)
        self.assertEqual(self.booked(self.first), [-5.0, 10.0])
        self.assertEqual(self.booked(self.second), [20.0])

    def test_one_journal_and_two_accounts(self):
        """From the card of a journal: its own file is for all accounts of the bank"""
        third = self.first.copy({"name": "Third bank"})
        data = coda(moves=[move(10, "one")], last=False)
        data += coda(SECOND, moves=[move(20, "two")])
        text = self.refused(data, journal_id=third.id)
        self.assertIn("different from the selected journal", text)
        text = self.refused(coda(moves=[move(10, "one")]), journal_id=self.second.id)
        self.assertIn("different from the selected journal", text)
        self.load(data, journal_id=self.first.id)
        self.assertEqual(self.booked(self.first), [10.0])
        self.assertEqual(self.booked(self.second), [20.0])

    def test_no_account(self):
        """Never on a journal that nobody chose"""
        nobody = coda("", moves=[move(10, "one")], structure="0")
        camt = """<?xml version="1.0" encoding="UTF-8"?>
<Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.02"><BkToCstmrStmt>
<GrpHdr><MsgId>1</MsgId><CreDtTm>2026-01-02T00:00:00</CreDtTm></GrpHdr>
<Stmt><Id>S1</Id><CreDtTm>2026-01-02T00:00:00</CreDtTm><Acct><Ccy>EUR</Ccy></Acct>
<Bal><Tp><CdOrPrtry><Cd>OPBD</Cd></CdOrPrtry></Tp><Amt Ccy="EUR">0.00</Amt>
<CdtDbtInd>CRDT</CdtDbtInd><Dt><Dt>2026-01-01</Dt></Dt></Bal>
<Bal><Tp><CdOrPrtry><Cd>CLBD</Cd></CdOrPrtry></Tp><Amt Ccy="EUR">10.00</Amt>
<CdtDbtInd>CRDT</CdtDbtInd><Dt><Dt>2026-01-02</Dt></Dt></Bal>
<Ntry><Amt Ccy="EUR">10.00</Amt><CdtDbtInd>CRDT</CdtDbtInd><Sts>BOOK</Sts>
<BookgDt><Dt>2026-01-02</Dt></BookgDt><ValDt><Dt>2026-01-02</Dt></ValDt>
<NtryDtls><TxDtls><RmtInf><Ustrd>one</Ustrd></RmtInf></TxDtls></NtryDtls></Ntry>
</Stmt></BkToCstmrStmt></Document>"""
        for data, name in (nobody, "a.coda"), (camt, "a.xml"):
            with self.subTest(name=name):
                self.assertIn("account number", self.refused(data, name))
                lines, _told = self.load(data, name, journal_id=self.second.id)
                self.assertEqual(lines.journal_id, self.second)
        # And one of them in a zip with another account stays on the chosen journal
        third = self.first.copy({"name": "Third bank"})
        self.set_account(third, "BE43000000000101")
        data = self.zip(
            a_xml=camt.replace("S1", "S2").replace("10.00", "12.00"),
            b_cod=coda("BE43000000000101", moves=[move(20, "two")]),
        )
        lines, _told = self.load(data, "all.zip", journal_id=third.id)
        self.assertEqual(lines.journal_id, third)

    def test_one_account_and_two_currencies(self):
        usd = self.env.ref("base.USD")
        usd.active = True
        data = coda(moves=[move(10, "one")], last=False)
        data += coda(moves=[move(20, "dollar")], currency="USD")
        _lines, told = self.load(data)
        self.assertEqual(self.booked(self.first), [10.0])
        self.assertIn(f"{FIRST}USD", "".join(told).replace(" ", ""))
        dollars = self.first.copy({"name": "Dollars", "currency_id": usd.id})
        dollars.bank_account_id = self.first.bank_account_id
        lines, _told = self.load(coda(moves=[move(20, "dollar")], currency="USD"))
        self.assertEqual(lines.journal_id, dollars)
        lines, _told = self.load(
            coda(moves=[move(30, "dollar")], currency="USD", paper="002"),
            journal_id=dollars.id,
        )
        self.assertEqual(lines.journal_id, dollars)

    def test_an_account_of_nobody(self):
        """The others are imported, and the bookkeeper is told"""
        stranger = "BE43000000000101"
        data = coda(moves=[move(10, "one")], last=False)
        data += coda(stranger, moves=[move(20, "two")])
        for content, name in (
            (data, "statement.coda"),
            (
                self.zip(
                    a_cod=coda(stranger, moves=[move(20, "two")]),
                    b_cod=coda(moves=[move(11, "other")], paper="002"),
                ),
                "all.zip",
            ),
        ):
            with self.subTest(name=name):
                lines, told = self.load(content, name)
                self.assertEqual(len(lines), 1)
                self.assertEqual(lines.journal_id, self.first)
                self.assertIn(stranger, " ".join(told))
        self.assertIn(stranger, self.refused(coda(stranger, moves=[move(1, "x")])))

    # In a zip --------------------------------------------------------------------

    def zip(self, **files):
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as archive:
            for name, content in files.items():
                archive.writestr(name.replace("_", "."), content)
        return out.getvalue()

    def test_a_zip(self):
        """A bank calls it .txt as well, and .txt in a zip was always skipped"""
        _lines, told = self.load(
            self.zip(
                a_txt=coda(moves=[move(10, "one")]),
                b_CD2=coda(SECOND, moves=[move(20, "two")]),
                c_cod=coda(SECOND, empty=True),
                readme_txt="Hello",
                d_pdf="%PDF-1.4",
            ),
            "all.zip",
        )
        self.assertEqual(self.booked(self.first), [10.0])
        self.assertEqual(self.booked(self.second), [20.0])
        self.assertIn("readme.txt", "".join(told))
        self.assertIn("d.pdf", "".join(told))
        self.assertNotIn("a.txt", "".join(told))

    def test_a_zip_with_half_a_file(self):
        good = coda(moves=[move(10, "one")])
        text = self.refused(self.zip(a_txt=good, b_txt=good[:400]), "all.zip")
        self.assertIn("b.txt", text)
        self.assertIn("damaged", text)

    # Matching --------------------------------------------------------------------

    def invoice(self, amount, reference=None):
        invoice = self.init_invoice(
            "out_invoice",
            partner=self.partner_a,
            amounts=[amount],
            taxes=[],
            post=False,
        )
        if reference:
            invoice.payment_reference = reference
        invoice.action_post()
        return invoice

    def test_structured_communication(self):
        """Paid by an account that nobody knows"""
        # The first is the example that everybody uses, and its check number is wrong
        for number, kind, digits, is_paid in (
            ("+++123/4567/89002+++", "101", "123456789002", True),
            ("+++090/9337/55493+++", "102", "090933755493", True),
            ("+++123/4567/89012+++", "101", "123456789012", False),
        ):
            with self.subTest(number=number):
                invoice = self.invoice(121.0, number)
                lines, _told = self.load_all(
                    coda(
                        moves=[
                            move(
                                121,
                                kind + digits,
                                structured=True,
                                account=PAYER,
                                ref=f"R{digits}",
                            )
                        ],
                        number=digits[-3:],
                        paper=digits[-3:],
                    ),
                    _test_account_reconcile_oca=True,
                )
                self.assertEqual(lines.payment_ref, number)
                self.assertEqual(lines.is_reconciled, is_paid)
                self.assertEqual(invoice.payment_state == "not_paid", not is_paid)

    def test_a_known_payer_with_a_wrong_check_number(self):
        """+++123/4567/89012+++ of the contact that has the account"""
        invoice = self.invoice(121.0, "+++123/4567/89012+++")
        self.env["res.partner.bank"].create(
            {"acc_number": PAYER, "partner_id": self.partner_a.id}
        )
        lines, _told = self.load_all(
            coda(moves=[move(121, "101123456789012", structured=True, account=PAYER)]),
            _test_account_reconcile_oca=True,
        )
        self.assertEqual(lines.partner_id, self.partner_a)
        self.assertTrue(lines.is_reconciled)
        self.assertNotEqual(invoice.payment_state, "not_paid")

    def test_iso_reference(self):
        invoice = self.invoice(50.0, "RF18539007547034")
        lines, _told = self.load_all(
            coda(moves=[move(50, "100RF18539007547034", structured=True)]),
            _test_account_reconcile_oca=True,
        )
        self.assertEqual(lines.payment_ref, "RF18539007547034")
        self.assertNotEqual(invoice.payment_state, "not_paid")

    def test_invoice_number_cut_by_the_record(self):
        """The bank goes on in the next record, in the middle of a word"""
        invoice = self.invoice(75.0)
        for place in (53, 106):
            start = place - len(invoice.name) + 3
            text = "x" * (start - 1) + " " + invoice.name + " thanks"
            self.assertNotEqual(text[place - 1], " ")
            lines, _told = self.load_all(
                coda(
                    moves=[move(75 if place == 53 else 1, text)],
                    number=str(place).zfill(3),
                    paper=str(place).zfill(3),
                ),
                _test_account_reconcile_oca=True,
            )
            self.assertEqual(lines.payment_ref, text)
        self.assertNotEqual(invoice.payment_state, "not_paid")

    # What the bookkeeper sees ----------------------------------------------------

    def test_a_transaction(self):
        lines, _told = self.load_all(
            coda(
                moves=[
                    move(
                        250.1,
                        "Order 7 <b> & more",
                        name="HARBOUR BAKERY",
                        account=DUTCH,
                        ref="REF-1",
                        infos=["Free words that go on " + "y" * 200 + " END"],
                    )
                ]
            )
        )
        self.assertEqual(lines.payment_ref, "Order 7 <b> & more")
        self.assertEqual(lines.partner_name, "HARBOUR BAKERY")
        self.assertEqual(lines.account_number, DUTCH)
        self.assertEqual(lines.ref, "REF-1")
        self.assertEqual(lines.date, date(2024, 9, 10))
        self.assertEqual(lines.statement_id.name, "2024/001")
        for words in ("Order 7 &lt;b&gt; &amp; more", "y" * 200 + " END"):
            self.assertIn(words, lines.narration)

    def test_over_new_year(self):
        """The numbers start again, and so nothing is taken for the one of last year"""
        ticket = move(-2, "Ticket", ref="", day="311225")
        lines, _told = self.load_all(
            coda(moves=[ticket], new_day="311225", old_day="301225", paper="250")
        )
        self.assertEqual(lines.statement_id.name, "2025/250")
        names = []
        for year, start in (("25", -2), ("26", -4)):
            lines, _told = self.load_all(
                coda(
                    moves=[move(-2, "Ticket", ref="", day="0201" + year)],
                    start=start,
                    old_day="3112" + f"{int(year) - 1}",
                    new_day="0201" + year,
                )
            )
            names += lines.statement_id.mapped("name")
        self.assertEqual(names, ["2025/001", "2026/001"])
        self.assertEqual(len(self.booked(self.first)), 3)

    def test_a_statement_without_a_number_on_paper(self):
        moves = [move(1, "one")]
        for number, name in (("007", "2024/007"), ("000", "2024-09-10")):
            lines, _told = self.load_all(
                coda(moves=[*moves], paper="000", number=number)
            )
            self.assertEqual(lines.statement_id.name, name)
            moves = [move(1, "two", ref="OTHER")]

    def test_language(self):
        """The labels in the narration are translated: still the same transaction"""
        data = coda(moves=[move(10, "one", name="HARBOUR BAKERY", ref="")])
        self.load_all(data)
        self.env["res.lang"]._activate_lang("nl_NL")
        self.env["ir.module.module"]._load_module_terms(
            ["account_statement_import_coda", "pan_l10n_be_coda"], ["nl_NL"]
        )
        self.bookkeeper.lang = "nl_NL"
        text = self.refused(data[:500], lang="nl_NL")
        self.assertIn("beschadigd", text)
        self.refused(data, lang="nl_NL")
        self.assertEqual(self.booked(self.first), [10.0])
