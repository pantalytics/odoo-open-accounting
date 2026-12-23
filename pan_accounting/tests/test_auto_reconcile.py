# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""What an import books by itself. OCA skips that in tests, so here it is switched on."""

from odoo import Command, fields
from odoo.tests import tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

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
                (-12.0, self.partner_a, False),
                (-50.0, self.partner_b, False),
                (-50.0, self.env["res.partner"], False),
                (-50.0, self.partner_a, True),
            ):
                line = self.imported((text, amount), partner_id=contact.id)
                self.assertEqual(line.is_reconciled, booked, (text, amount))
                # Only the contact is missing: the user can validate it
                if not booked:
                    ready = bool(line.reconcile_data_info["counterparts"])
                    self.assertEqual(ready, not contact, (text, amount))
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
        self.assertTrue(line.is_reconciled)

    def test_the_end_of_a_number_that_is_a_date(self):
        self.invoice(100.0, payment_reference="INV-12-2026")
        lines = self.imported(("2026", 100.0), ("12-2026", 100.0))
        self.assertEqual(lines.mapped("is_reconciled"), [False, False])

    def test_a_bill(self):
        bill = self.invoice(
            80.0, move_type="in_invoice", payment_reference="F 2026-778"
        )
        self.assertFalse(self.imported(("Bill F2026-778", 80.0)).is_reconciled)
        self.assertTrue(self.imported(("Bill f 2026 778", -80.0)).is_reconciled)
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
