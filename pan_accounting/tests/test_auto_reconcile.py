# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""What an import books by itself. OCA skips that in tests, so here it is switched on."""

from unittest.mock import patch

from psycopg2.errors import SerializationFailure

from odoo import Command, fields
from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tools import SQL, mute_logger

from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.addons.base.tests.test_ir_cron import CronMixinCase

from ..models.bank_text import has_check_number, tells_apart

BILLS = [
    ("12-2026", 1500.0),
    ("2026-12", 900.0),
    ("2026", 750.0),
    ("1234", 640.0),
    ("1001", 330.0),
    ("7", 500.0),
    ("50", 85.0),
    ("december 2026", 1250.0),
    ("Q4-2026", 610.0),
    ("week 51", 480.0),
    ("20261223", 222.0),
    ("F-2026-12", 999.0),
    ("Huur 12-2026", 1111.0),
    ("Order 1001", 1700.0),
    ("Factuur 7", 800.0),
]
INVOICES = [
    ("4500", 2000.0),
    ("2025-12", 700.0),
    ("9876", 60.0),
    ("Offerte 12", 350.0),
]
# The reference of a bill and the text of another payment, in any language
SAME_WORDS = [
    "Contributie 2026",
    "Huur december 2026",
    "Premie Q4 2026",
    "Dezember 2026",
    "décembre 2026",
    "Abonnement 2026",
]
# (text, amount), as Dutch banks write them. Invented shops and people.
BANK_TEXTS = [
    # the reviewer's
    ("Betaalautomaat 23-12-2026 14:05 Kantoorhuis Delft Pas 012", -12.40),
    ("Transactie 2026-12-23T14:05:11 Term AB12C3", -18.95),
    ("Bankkosten december 2026", -9.95),
    ("Tankstation Weg 7 1234 AB Delft", -61.20),
    ("Order 1001", -12.40),
    ("Loon 4500 week 50", 25.0),
    ("7", -12.0),
    # card
    ("BEA, Betaalpas Bakker Jansen,PAS123 NR:1234, 23.12.26/09:14 DELFT", -7.35),
    ("GEA, Geldautomaat Markt 7 NR:1001, 22-12-2026/18:22", -50.0),
    ("Pinbetaling 21-12-2026 12:07 Pasvolgnr 007 Transactie 1234", -23.10),
    ("Contactloos Lunchhoek 2026-12-19 12:31 Term 9876", -14.50),
    ("Apple Pay Supermarkt 1001 Rotterdam 20-12-2026", -33.33),
    ("Creditcard afrekening 12-2026", -412.18),
    # direct debit
    (
        "SEPA Incasso algemeen doorlopend Incassant: NL12ZZZ123456780000 "
        "Kenmerk: 2026-12 Machtiging: 1234 Energie december 2026",
        -189.0,
    ),
    ("Incasso Water 4e kwartaal 2026 klantnr 4500", -61.05),
    ("Telecom Zakelijk factuur dec-2026 klant 1001", -45.0),
    ("Verzekering polis 1234 periode 01-12-2026 t/m 31-12-2026", -88.12),
    ("Lease termijn 7 van 60 contract 2026-12", -299.0),
    ("Software abonnement 12-2026 user 50", -29.0),
    ("Contributie 2026", -125.0),
    # salary
    ("Salaris december 2026", -2150.33),
    ("Loon week 51 2026", -480.0),
    ("Loon periode 12-2026 pers.nr 1001", -1875.0),
    ("Vakantiegeld 2026 medewerker 7", -640.0),
    ("Reiskosten 12-2026 50 km", -11.50),
    ("Voorschot loon december 2026", -300.0),
    # rent
    ("Huur december 2026", -1450.0),
    ("Huur 12-2026 bedrijfsruimte Kade 7", -975.0),
    ("Huur Q4-2026 opslag box 50", -210.0),
    ("Servicekosten 2026 unit 1234", -240.0),
    # tax office
    (
        "Belastingdienst Omzetbelasting 4e kwartaal 2026 "
        "betalingskenmerk 1234 5678 9012 3456",
        -3120.0,
    ),
    ("Loonheffingen 2026-12 kenmerk 0012345678901234", -899.0),
    ("Teruggaaf omzetbelasting 11-2026", 512.0),
    ("Motorrijtuigenbelasting 23-12-2026 AB-123-C", -77.0),
    # iDEAL
    ("iDEAL 23-12-2026 11:02 0050001234567890 Webwinkel bestelling 1001", -54.90),
    ("iDEAL betaling Order 1001 Boekenshop", -21.99),
    ("NL53 Betaling via iDEAL 2026-12 ref 9876", 12.0),
    ("Donatie actie 2026", -10.0),
    # refunds, and customers
    ("Retour bestelling 1234 22-12-2026", 34.95),
    ("Terugboeking incasso 12-2026 reden MD06", 189.0),
    ("Creditnota 9876 retour", 20.0),
    ("Refund 4500", 15.0),
    ("Betaling lidnr 9876 december", 30.0),
    ("Offerte 12 aanbetaling", 100.0),
    ("Afrekening 2025-12 verrekend", 88.0),
    # bank
    ("Kosten zakelijk pakket 12-2026", -14.95),
    ("Rente 01-10-2026 t/m 31-12-2026", 3.21),
    ("Spaarrekening overboeking 20261223", -1000.0),
    ("Provisie valuta 2026-12-23 F-2026-12", -2.50),
    # the same amount as a bill, by chance
    ("Betaalautomaat 23-12-2026 Bouwmarkt 1001", -1500.0),
    ("Bonus december 2026", -1250.0),
    ("Verkeersboete 2026", -750.0),
    ("Parkeren week 51", -480.0),
    ("Overboeking 4500", 2000.0),
]


@tagged("post_install", "-at_install")
class TestAutoReconcile(AccountTestInvoicingCommon, CronMixinCase):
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
        """The last digits, only for a contact that is known"""
        invoice = self.invoice(100.0, "INV/2026/00012")
        mine = {"partner_id": self.partner_a.id}
        for text, amount, vals in (
            ("Factuur 00012", 99.0, mine),
            ("Factuur 012", 100.0, mine),
            ("Factuur 00012", 100.0, {"partner_id": self.partner_b.id}),
            ("Factuur 00012", 100.0, {}),
        ):
            line = self.imported((text, amount), **vals)
            self.assertFalse(line.is_reconciled, text)
        self.assertTrue(line.reconcile_data_info["counterparts"], "a suggestion")
        self.assertTrue(self.imported(("Factuur 00012", 100.0), **mine).is_reconciled)
        self.assertEqual(invoice.payment_state, "paid")

    def test_the_last_digits_of_two_invoices(self):
        for name in ("INV/2025/00012", "INV/2026/00012"):
            self.invoice(100.0, payment_reference=name)
        line = self.imported(("Factuur 00012", 100.0), partner_id=self.partner_a.id)
        self.assertFalse(line.is_reconciled)

    def test_the_whole_number_with_another_amount(self):
        invoice = self.invoice(100.0, "INV/2026/00012")
        for amount in (40.0, 140.0):
            line = self.imported(("INV/2026/00012", amount))
            self.assertFalse(line.is_reconciled, amount)
            self.assertTrue(line.reconcile_data_info["counterparts"], amount)
        self.assertEqual(invoice.amount_residual, 100.0)

    def test_check_numbers(self):
        for good in (
            "+++090/9337/55493+++",
            "090933755493",
            "RF18 5390 0754 7034",
            "RF18539007547034",
            "8234 5678 9012 3456",
            "377654321",
        ):
            self.assertTrue(has_check_number(good), good)
        for bad in (
            "+++090/9337/55494+++",
            "RF19 5390 0754 7034",
            "7781200",  # a betalingskenmerk of 7 has no check digit
            "0000000000000000",
            "Factuur 090933755493",
            "2026-12-23",
            "",
        ):
            self.assertFalse(has_check_number(bad), bad)

    def test_a_structured_reference(self):
        """Booked without a contact, when it is on one open bill"""
        for reference, text in (
            ("+++090/9337/55493+++", "Domiciliering 090/9337/55493 december"),
            ("RF18539007547034", "Betaling RF18 5390 0754 7034"),
            ("8234567890123456", "Belastingdienst 8234 5678 9012 3456"),
        ):
            bill = self.invoice(
                80.0, move_type="in_invoice", payment_reference=reference
            )
            self.assertFalse(self.imported((text, -30.0)).is_reconciled, text)
            wrong = text.replace("5", "6")
            self.assertFalse(self.imported((wrong, -80.0)).is_reconciled, wrong)
            twin = self.invoice(
                95.0,
                move_type="in_invoice",
                payment_reference=reference,
                partner_id=self.partner_b.id,
                ref="twin",
            )
            self.assertFalse(self.imported((text, -80.0)).is_reconciled, "on two")
            twin.button_draft()
            self.assertTrue(self.imported((text, -80.0)).is_reconciled, text)
            self.assertEqual(bill.payment_state, "paid")

    def test_the_contact_is_guessed_by_name(self):
        """OCA takes any contact whose name contains the one of the bank"""
        self.partner_a.name = "Tennisvereniging Delft"
        bill = self.invoice(
            100.0, move_type="in_invoice", payment_reference="Contributie 2026"
        )
        vals = {"partner_name": "Vereniging", "account_number": "NL20INGB0001234567"}
        line = self.imported(("Contributie 2026", -100.0), **vals)
        self.assertEqual(line.partner_id, self.partner_a)
        self.assertFalse(line.is_reconciled)
        self.assertTrue(line.reconcile_data_info["counterparts"], "a suggestion")
        # and by the bank account it is known, unless two contacts have it
        account = {"acc_number": "NL20 INGB 0001 2345 67"}
        Account = self.env["res.partner.bank"]
        other = Account.create({**account, "partner_id": self.partner_b.id})
        Account.create({**account, "partner_id": self.partner_a.id})
        for given in ({}, {"partner_id": self.partner_a.id}):
            line = self.imported(("Contributie 2026", -100.0), **vals, **given)
            self.assertFalse(line.is_reconciled, "on two contacts")
        other.active = False
        line = self.imported(("Contributie 2026", -100.0), **vals)
        self.assertTrue(line.is_reconciled)
        self.assertEqual(bill.payment_state, "paid")

    def test_the_contact_is_a_person_of_the_customer(self):
        person = self.env["res.partner"].create(
            {"name": "Person", "parent_id": self.partner_a.id}
        )
        invoice = self.invoice(100.0, "INV/2026/00012", partner_id=person.id)
        line = self.imported(("INV/2026/00012", 40.0), partner_id=self.partner_a.id)
        self.assertTrue(line.is_reconciled)
        self.assertEqual(invoice.amount_residual, 60.0)

    def test_all_invoices_in_the_text(self):
        """One payment that is the sum of what it names, a credit note as well"""
        names = [f"INV/2026/0002{n}" for n in range(3)]
        invoices = [
            self.invoice(amount, name)
            for name, amount in zip(names, (100.0, 50.5, 25.0), strict=True)
        ]
        text = " en ".join(names)
        mine = {"partner_id": self.partner_a.id}
        for amount, vals in ((175.5, {}), (175.0, mine), (176.0, mine)):
            self.assertFalse(self.imported((text, amount), **vals).is_reconciled)
        line = self.imported((text, 175.5), **mine)
        self.assertTrue(line.is_reconciled)
        self.assertEqual({move.payment_state for move in invoices}, {"paid"})

        invoice = self.invoice(100.0, "INV/2026/00030")
        credit = self.invoice(20.0, "RINV/2026/00007", move_type="out_refund")
        line = self.imported(("INV/2026/00030 -/- RINV/2026/00007", 80.0), **mine)
        self.assertTrue(line.is_reconciled)
        self.assertEqual(invoice.amount_residual + credit.amount_residual, 0.0)
        self.assertFalse(line.line_ids.filtered(lambda ln: ln.name == "Suspense"))

    def analyze(self):
        """What autovacuum does in real books. In a test it sees none of our entries, and
        would tell PostgreSQL that the tables are empty: this also keeps it away."""
        self.env.flush_all()
        self.env.cr.execute(
            "ANALYZE account_move, account_move_line, account_bank_statement_line"
        )

    def test_every_text_contact_and_amount(self):
        """All bank texts, with each contact and each amount, on all bills at once"""
        partners = (self.env["res.partner"], self.partner_a, self.partner_b)
        bills = {}
        for reference, amount in BILLS + [
            (word, 100.0 + n) for n, word in enumerate(SAME_WORDS)
        ]:
            bills[reference] = self.invoice(
                amount, move_type="in_invoice", payment_reference=reference
            )
        self.analyze()
        texts = [text for text, _amount in BANK_TEXTS] + SAME_WORDS + list(bills)
        self.assertGreaterEqual(len(texts), 75)
        cases, vals = [], []
        for text in texts:
            for reference, bill in bills.items():
                if reference.lower() not in text.lower():
                    continue
                for partner in partners:
                    for more in (0.0, -10.0, 10.0):
                        cases.append((text, partner, more, bill))
                        vals.append(
                            {
                                "journal_id": self.bank.id,
                                "date": self.today,
                                "payment_ref": text,
                                "amount": -bill.amount_total - more,
                                "partner_id": partner.id,
                            }
                        )
        lines = self.env["account.bank.statement.line"].create(vals)
        matches = lines._pan_matches()
        booked = set()
        for line, (text, partner, more, bill) in zip(lines, cases, strict=True):
            items, certain = matches.get(line.id, ((), False))
            if not certain:
                continue
            what = (text, partner.name, line.amount)
            self.assertEqual(partner, self.partner_a, what)
            move = self.env["account.move.line"].browse(items).move_id
            self.assertEqual(-line.amount, move.amount_total, what)
            self.assertIn(move.payment_reference.lower(), text.lower(), what)
            if text == bill.payment_reference:
                booked.add((text, more))
        for text in SAME_WORDS:
            self.assertIn((text, 0.0), booked, "the known contact, the exact amount")
            self.assertNotIn((text, -10.0), booked, "no part on a date")

    def test_what_a_reference_says(self):
        for when in (
            *SAME_WORDS,
            "12-2026",
            "2026-12-23",
            "23.12.26",
            "20261223",
            "23122026",
            "202612",
            "week 51",
            "Q4-2026",
        ):
            self.assertFalse(tells_apart(when), when)
        for which in ("INV/2026/00012", "20260012", "F-2026-1234", "BILL/2026/12/0001"):
            self.assertTrue(tells_apart(which), which)

    def test_what_it_costs(self):
        """The rows PostgreSQL goes through grow with the lines and the items, and not
        with one times the other"""
        items, count = 3000, 400
        receivable = self.company_data["default_account_receivable"]
        income = self.company_data["default_account_revenue"]
        entry = self.env["account.move"].create(
            {
                "line_ids": [
                    Command.create({"account_id": receivable.id, "balance": n + 1})
                    for n in range(items)
                ]
                + [
                    Command.create(
                        {
                            "account_id": income.id,
                            "balance": -items * (items + 1) / 2,
                        }
                    )
                ]
            }
        )
        entry.action_post()
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE account_move_line SET ref = 'F-2026-' || (100000 + balance::int) "
            "WHERE move_id = %s",
            [entry.id],
        )
        self.env.invalidate_all()
        self.analyze()
        lines = self.env["account.bank.statement.line"].create(
            [
                {
                    "journal_id": self.bank.id,
                    "date": self.today,
                    "payment_ref": f"Betaling van factuur F-2026-{100001 + n} pas {n}",
                    "amount": n + 1,
                    "partner_id": False,
                }
                for n in range(count)
            ]
        )

        self.analyze()

        def work(node):
            rows = node["Actual Rows"] + sum(
                value for key, value in node.items() if key.startswith("Rows Removed")
            )
            return rows * node["Actual Loops"] + sum(map(work, node.get("Plans", [])))

        queries = []
        cls = self.env.registry["account.bank.statement.line"]
        for name in ("_pan_items_query", "_do_auto_reconcile_invoices_query"):
            method = getattr(cls, name)

            def note(record, *args, method=method):
                query = method(record, *args)
                queries.append(query if isinstance(query, SQL) else query.select())
                return query

            patcher = patch.object(cls, name, note)
            patcher.start()
            self.addCleanup(patcher.stop)
        _rest, done = lines._do_auto_reconcile_invoices()
        self.assertEqual(len(done), count)
        self.assertEqual(len(queries), 2)
        for query in queries:
            for off in ("enable_material", "enable_hashjoin"):
                self.env.cr.execute(SQL("SET LOCAL %s = off", SQL.identifier(off)))
                self.env.cr.execute(SQL("EXPLAIN (ANALYZE, FORMAT JSON) %s", query))
                [[plan]] = self.env.cr.fetchone()
                self.env.cr.execute(SQL("SET LOCAL %s = on", SQL.identifier(off)))
                self.assertLess(work(plan["Plan"]), items * count / 2, off)

    def test_a_big_import_is_matched_later(self):
        """The user does not wait for it, and what somebody did by then stays"""
        invoices = [self.invoice(100.0 + n, f"INV/2026/0010{n}") for n in range(5)]
        cron = self.env.ref("pan_accounting.ir_cron_match_bank_lines")
        with (
            patch(
                "odoo.addons.pan_accounting.models.account_bank_statement_line"
                ".MATCH_AT_ONCE",
                4,
            ),
            self.capture_triggers(cron.id) as triggers,
        ):
            lines = self.imported(
                *((move.name, move.amount_total) for move in invoices)
            )
        self.assertEqual(len(triggers.records), 1)
        self.assertEqual(set(lines.mapped("is_reconciled")), {False})
        self.assertFalse(lines.partner_id)
        by_hand = lines[0]
        by_hand.partner_id = self.partner_a
        by_hand._add_account_move_line(invoices[1].line_ids.filtered("debit"))
        data = by_hand.reconcile_data

        call = type(lines)._pan_match_now
        broken = lines[1]

        def fails(record):
            call(record)
            if broken in record:
                raise ValueError("broken")

        with (
            self.enter_registry_test_mode(),
            patch.object(type(lines), "_pan_match_now", fails),
            mute_logger(
                "odoo.addons.pan_accounting.models.account_bank_statement_line"
            ),
        ):
            cron.method_direct_trigger()
        self.env.invalidate_all()
        self.assertFalse(any(lines.mapped("pan_to_match")))
        self.assertEqual(by_hand.reconcile_data, data)
        self.assertEqual(
            lines.mapped("is_reconciled"), [False, False, True, True, True]
        )

    def test_a_job_goes_on_without_what_somebody_has(self):
        """One transaction is open on a screen, the invoice of another is changed"""
        invoices = [self.invoice(100.0 + n, f"INV/2026/0020{n}") for n in range(4)]
        cron = self.env.ref("pan_accounting.ir_cron_match_bank_lines")
        where = "odoo.addons.pan_accounting.models.account_bank_statement_line"
        with patch(f"{where}.MATCH_AT_ONCE", 3):
            lines = self.imported(
                *((move.name, move.amount_total) for move in invoices)
            )
        self.env["ir.cron.trigger"].search([]).unlink()
        call, held, changed = type(lines)._pan_match_now, lines[0], lines[1]

        def match(record):
            if changed in record:
                raise SerializationFailure("changed by somebody else")
            call(record)

        with (
            self.enter_registry_test_mode(),
            patch(f"{where}.take_free", lambda records: records - held),
            patch.object(type(lines), "_pan_match_now", match),
        ):
            cron.method_direct_trigger()
        self.env.invalidate_all()
        self.assertEqual(lines.mapped("is_reconciled"), [False, False, True, True])
        self.assertEqual(lines.mapped("pan_to_match"), [True, True, False, False])
        later = self.env["ir.cron.trigger"].search([("cron_id", "=", cron.id)])
        self.assertEqual(len(later), 1)
        self.assertGreater(later.call_at, fields.Datetime.now())
        with self.enter_registry_test_mode():
            cron.method_direct_trigger()
        self.env.invalidate_all()
        self.assertEqual(set(lines.mapped("is_reconciled")), {True})

    def test_a_part_of_the_amount(self):
        invoice = self.invoice(100.0, "INV/2026/00012")
        text = "INV/2026/00012 part 1"
        # booked for the customer who pays, else ready for the user to validate
        waiting = self.imported((text, 40.0))
        self.assertFalse(waiting.is_reconciled)
        self.assertTrue(waiting.reconcile_data_info["counterparts"])
        line = self.imported((text, 40.0), partner_id=self.partner_a.id)
        self.assertTrue(line.is_reconciled)
        self.assertEqual(invoice.amount_residual, 60.0)
        # more than what is open is for a person
        self.assertFalse(self.imported(("INV/2026/00012 rest", 75.0)).is_reconciled)
        self.assertEqual(invoice.amount_residual, 60.0)

    def test_a_part_of_a_bill(self):
        """A number of the vendor is also a customer number, a postcode, a time, a group
        of an IBAN or a bank card, so a part of a bill is for the user"""
        for reference, text in (
            ("10012", "Factuur 2612099 klantnr 10012"),
            ("1234", "Tankstation Weg 7 1234 AB Delft"),
            ("1435", "Betaalautomaat 14:35 Kantoorhuis Delft"),
            ("0417", "Overboeking NL91 ABNA 0417 1643 00"),
            ("PAS999", "Betaalautomaat Kantoorhuis PAS999"),
            ("F-2026-778", "Factuur F-2026-778"),
        ):
            bill = self.invoice(
                480.0, move_type="in_invoice", payment_reference=reference
            )
            other = self.invoice(
                95.0, move_type="in_invoice", payment_reference="2612044"
            )
            line = self.imported((text, -45.0), partner_id=self.partner_a.id)
            self.assertFalse(line.is_reconciled, text)
            self.assertTrue(line.reconcile_data_info["counterparts"], text)
            self.assertEqual(bill.amount_residual, 480.0, text)
            self.assertEqual(other.amount_residual, 95.0, text)
            # all of it is certain enough
            line = self.imported((text, -480.0), partner_id=self.partner_a.id)
            self.assertTrue(line.is_reconciled, text)
            other.button_draft()

    def test_a_part_of_our_invoice(self):
        """Only on our own number, with its letters, or our reference with a check number"""
        mine = {"partner_id": self.partner_a.id}
        for name, reference, text, booked in (
            ("INV/2026/00021", False, "Deel INV/2026/00021", True),
            ("INV/2026/00022", "+++090/9337/55493+++", "090/9337/55493", True),
            ("INV/2026/00023", "10012", "Factuur 2612099 klantnr 10012", False),
            ("INV/2026/00024", "PAS999", "Betaalautomaat PAS999", False),
            ("INV/2026/00025", False, "Factuur 00025", False),
            ("20260026", False, "Factuur 20260026", False),
        ):
            vals = {"payment_reference": reference} if reference else {}
            invoice = self.invoice(480.0, name, **vals)
            line = self.imported((text, 45.0), **mine)
            self.assertEqual(line.is_reconciled, booked, text)
            self.assertEqual(invoice.amount_residual, 435.0 if booked else 480.0, text)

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
        lines = self.imported(
            ("INV/2026/00012", 40.0),
            ("INV/2026/00012", 60.0),
            partner_id=self.partner_a.id,
        )
        self.assertEqual(lines.mapped("is_reconciled"), [True, True])
        self.assertEqual(invoice.payment_state, "paid")

    def test_bank_texts_that_only_look_like_a_reference(self):
        """Bills and invoices with short references are open. What the bank says about
        other payments books nothing on them, also not when the amount is the same."""
        bills = self.env["account.move"]
        for reference, amount in BILLS:
            bills += self.invoice(
                amount, move_type="in_invoice", payment_reference=reference
            )
        for reference, amount in INVOICES:
            bills += self.invoice(amount, payment_reference=reference)
        left = bills.mapped("amount_residual")
        lines = self.imported(*BANK_TEXTS)
        self.assertGreaterEqual(len(BANK_TEXTS), 46)
        self.assertEqual([line.payment_ref for line in lines if line.is_reconciled], [])
        self.assertEqual(bills.mapped("amount_residual"), left)

    def test_a_short_reference_with_contact_and_amount(self):
        for text in ("Factuur 1001", "1001"):
            bill = self.invoice(50.0, move_type="in_invoice", payment_reference="1001")
            for amount, contact, booked in (
                (-52.0, self.partner_a, False),
                (-50.0, self.partner_b, False),
                (-50.0, self.env["res.partner"], False),
                (-50.0, self.partner_a, True),
            ):
                line = self.imported((text, amount), partner_id=contact.id)
                self.assertEqual(line.is_reconciled, booked, (text, amount))
                # Only the contact is missing: the user can validate it
                if not booked and not contact:
                    self.assertTrue(line.reconcile_data_info["counterparts"])
            self.assertEqual(bill.payment_state, "paid")

    def test_a_reference_without_a_digit(self):
        """A word is in many texts, also of this vendor and for this amount"""
        bill = self.invoice(
            50.0, move_type="in_invoice", payment_reference="Contributie"
        )
        line = self.imported(("Contributie club", -50.0), partner_id=self.partner_a.id)
        self.assertFalse(line.is_reconciled)
        self.assertEqual(bill.amount_residual, 50.0)

    def test_the_reference_of_a_vendor_with_another_amount(self):
        """Two shops can both have an Order 1001"""
        bill = self.invoice(
            500.0, move_type="in_invoice", payment_reference="Order 1001"
        )
        self.assertFalse(self.imported(("Order 1001", -12.4)).is_reconciled)
        self.assertEqual(bill.amount_residual, 500.0)
        line = self.imported(("Order 1001", -12.4), partner_id=self.partner_a.id)
        self.assertFalse(line.is_reconciled)
        self.assertTrue(line.reconcile_data_info["counterparts"], "a suggestion")
        self.assertEqual(bill.amount_residual, 500.0)

    def test_the_reference_of_a_vendor_without_the_contact(self):
        """A word and a number: another shop can have it too, for the same amount"""
        bill = self.invoice(
            500.0, move_type="in_invoice", payment_reference="Order 1001"
        )
        line = self.imported(("Order 1001", -500.0))
        self.assertFalse(line.is_reconciled)
        self.assertTrue(line.reconcile_data_info["counterparts"], "a suggestion")
        self.assertEqual(bill.amount_residual, 500.0)

    def test_the_end_of_a_number_that_is_a_date(self):
        self.invoice(100.0, payment_reference="INV-12-2026")
        lines = self.imported(("2026", 100.0), ("12-2026", 100.0))
        self.assertEqual(lines.mapped("is_reconciled"), [False, False])

    def test_a_bill(self):
        bill = self.invoice(
            80.0, move_type="in_invoice", payment_reference="F 2026-778"
        )
        self.assertFalse(self.imported(("Bill F2026-778", 80.0)).is_reconciled)
        line = self.imported(("Bill f 2026 778", -80.0), partner_id=self.partner_a.id)
        self.assertTrue(line.is_reconciled)
        self.assertEqual(bill.payment_state, "paid")

    def test_another_currency(self):
        """100 dollars do not pay an invoice of 100 euros"""
        other = self.setup_other_currency("EUR", rates=[("1900-01-01", 0.5)])
        invoice = self.invoice(100.0, "INV/2026/00012", currency_id=other.id)
        for contact in (False, self.partner_a.id):
            line = self.imported(("Thanks INV/2026/00012", 100.0), partner_id=contact)
            self.assertFalse(line.is_reconciled)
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
        with self.assertRaises(UserError), self.env.cr.savepoint():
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
