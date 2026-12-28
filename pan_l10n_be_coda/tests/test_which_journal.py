# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""CODA in the table of pan_accounting: the same answers as for CAMT and OFX"""

from decimal import Decimal

from odoo.tests import tagged

from odoo.addons.pan_accounting.tests.test_which_journal import (
    MixedFiles,
    camt,
    camt_statement,
    zipped,
)
from odoo.addons.pan_accounting.tests.which_journal import (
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

from .coda import coda, figures, move

STRANGER = "BE43000000000101"


def one(account, currency="EUR", ident="S1", amounts=AMOUNTS, last=True):
    """One statement. Twelve positions or less is a number that is no IBAN, and
    more than 16 the number of a foreign account."""
    account = account or ""
    text = coda(
        account,
        moves=[move(float(amount), f"{ident} {n}") for n, amount in enumerate(amounts)],
        structure="0" if len(account) <= 12 else "2" if len(account) <= 16 else "3",
        currency=currency,
        last=last,
        paper=f"{sum(map(ord, ident)) % 1000:03}",
    )
    assert [m for st in figures(text) for m in st["moves"]] == [
        round(float(amount) * 1000) for amount in amounts
    ]
    return text


@tagged("post_install", "-at_install")
class TestWhichJournalCoda(AccountField, MixedFiles, WhichJournalCommon):
    FILE = "statement.coda"
    one = staticmethod(one)

    def make(self, account, **options):
        return one(account, **options)

    def join(self, *statements):
        return "".join(statements)

    def test_an_old_belgian_number(self):
        for number in ("539007547034", "539-0075470-34"):
            self.check(self.make(number), None, self.right)
        self.check(self.make("539007547035"), None, NOT_HERE)
        # It is in this number too, and that is not of the same account
        longer = self.journal("Longer", self.company, "NL11111539007547034")
        self.check(self.make("539007547034"), None, self.right)
        self.check(self.make("539007547034"), longer, DIFFERENT)
        old = self.journal("Old", self.company, "539-0075470-34")
        self.check(self.make("539007547034"), None, MORE)
        self.check(self.make("539007547034"), old, old)

    def test_the_statement_without_a_number_is_named(self):
        data = one(FIRST, ident="A") + one(None, ident="B")
        text = self.check(data, self.right, "has no account number")
        self.assertIn("2024/066", text)
        self.assertNotIn("2024/065", text)

    def test_a_file_with_all_accounts_of_the_bank(self):
        """From a card of one of them; what is not in these books is skipped"""
        twin = self.journal("Twin", self.company, FIRST)
        self.journal("There", self.other_company, STRANGER)
        data = one(FIRST) + one(STRANGER, ident="X")
        told = self.check(data, self.right, self.right)
        self.assertIn(STRANGER, told)
        self.check(data, twin, twin)
        self.check(data, None, MORE)
        self.check(data, self.other, "found for the file")
        self.check(one(STRANGER) + one(STRANGER, ident="X"), self.right, NOT_HERE)

    def test_the_chosen_journal_and_the_other_accounts(self):
        """Each on its own journal, and the chosen one is first for its number"""
        twin = self.journal("Twin", self.company, FIRST)
        three = (3, sum(map(Decimal, AMOUNTS)))
        data = one(FIRST) + one(SECOND, ident="X")
        before = self.books()[0]  # demo data has statements
        for card in (twin, self.right):
            with self.subTest(card=card.name), self.cr.savepoint() as savepoint:
                self.load(data, card)
                self.assertEqual(
                    self.books()[0],
                    before | {card.id: three, self.other.id: three},
                )
                savepoint.rollback()

    def test_nothing_is_skipped_and_booked_too(self):
        """The notice said skipped, and it was in the books of the other company"""
        self.other_company.currency_id = self.usd
        there = self.journal("There", self.other_company, STRANGER)
        data = one(STRANGER)
        self.check(data, None, NOT_HERE)
        self.check(data, there, "not the currency of the journal")
        told = self.check(one(STRANGER, currency="usd"), there, there)
        self.assertNotIn("skipped", told)

    def test_with_camt_in_a_zip(self):
        data = zipped(a_cod=one(FIRST), b_xml=camt(camt_statement(None)))
        self.check(data, None, NO_NUMBER, name="all.zip", halfway=True)
        self.check(data, self.right, self.right, times=2, name="all.zip")
        self.assertNotEqual(FIRST, SECOND)
