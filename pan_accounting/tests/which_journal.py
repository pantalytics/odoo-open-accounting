# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""Where does a bank file land? One table for every kind of file: what is in the account
field, and from where the bookkeeper started. What is booked is counted with SQL, and
compared with the amounts that were put in the file."""

import base64
import re
from decimal import Decimal

from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import new_test_user
from odoo.tools import mute_logger

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

FIRST, SECOND = "BE68539007547034", "BE71096123456769"
AMOUNTS = ("250.10", "-12.95", "1000.00")

NO_NUMBER = "no bank account number"
NOT_HERE = "There is no bank journal with account number"
DIFFERENT = "different from the selected journal"
MORE = "More than one bank journal"
CURRENCY = "not the currency of the journal"

# In the field, and then from the menu, the card of the journal that has the number, and
# the card of another journal. A name is where it lands, a sentence is why it is refused.
EMPTY = (None, "", "   ")
PUNCTUATION = ("-", "------", ".", "/", "_", "____________", "%", "?", "NOTPROVIDED")
PARTS = ("0", "BE", "BE68", "5390", "7034", "BE6853900754703", "E68539007547034")
UNKNOWN = ("BE43000000000101", "000000000000", "BE685390075470341")
WHOLE = (FIRST, "BE68 5390 0754 7034", "be68 5390 0754 7034", "BE68-5390-0754-7034")

QUIET = (
    "odoo.addons.account_statement_import_camt.wizard.account_statement_import",
    "odoo.addons.account_statement_import_ofx.wizard.account_statement_import",
)


class WhichJournalCommon(AccountTestInvoicingCommon):
    allow_inherited_tests_method = True  # the tests come from the mix-ins
    FILE = None  # the name of the file

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.eur, cls.usd = cls.env.ref("base.EUR"), cls.env.ref("base.USD")
        (cls.eur + cls.usd).active = True
        cls.company = cls.company_data["company"]
        cls.other_company = cls.setup_other_company(name="Other company")["company"]
        (cls.company + cls.other_company).currency_id = cls.eur
        cls.env["account.journal"].search(
            [
                ("type", "=", "bank"),
                ("company_id", "in", (cls.company + cls.other_company).ids),
            ]
        ).active = False
        cls.right = cls.journal("Right", cls.company, FIRST)
        cls.other = cls.journal("Other", cls.company, SECOND)
        cls.bookkeeper = new_test_user(
            cls.env,
            login="pan_which_journal",
            groups="base.group_user,account.group_account_user",
            company_id=cls.company.id,
            company_ids=[Command.set((cls.company + cls.other_company).ids)],
        )

    @classmethod
    def journal(cls, name, company, number=None, currency=None):
        journal = (
            cls.env["account.journal"]
            .with_company(company)
            .create(
                {
                    "name": name,
                    "code": f"W{name[:4]}",
                    "type": "bank",
                    "company_id": company.id,
                    "currency_id": currency and currency.id,
                }
            )
        )
        if number:
            cls.give(journal, number)
        return journal

    @classmethod
    def give(cls, journal, number):
        Bank = cls.env["res.partner.bank"].with_context(active_test=False)
        partner = journal.company_id.partner_id
        bank = Bank.search(
            [
                ("partner_id", "=", partner.id),
                ("sanitized_acc_number", "=", re.sub(r"\W", "", number)),
            ]
        )
        journal.bank_account_id = bank or Bank.create(
            {"acc_number": number, "partner_id": partner.id}
        )

    def wizard_vals(self):
        return {}

    def load(self, data, card=None, name=None, user=None, company=None):
        company = company or self.company
        user = user or self.bookkeeper
        context = {
            "allowed_company_ids": (company + (user.company_ids - company)).ids,
            **({"journal_id": card.id} if card else {}),
        }
        data = data if isinstance(data, bytes) else data.encode()
        wizard = (
            self.env["account.statement.import"]
            .with_user(user)
            .with_context(**context)
            .create(
                {
                    "statement_file": base64.b64encode(data),
                    "statement_filename": name or self.FILE,
                    **self.wizard_vals(),
                }
            )
        )
        return wizard._import_file()["notifications"]

    def books(self):
        """All that an import writes, straight from the database"""
        self.env.flush_all()
        self.env.cr.execute(
            """SELECT journal_id, count(*), sum(amount)::text
                 FROM account_bank_statement_line GROUP BY journal_id"""
        )
        lines = {row[0]: (row[1], Decimal(row[2])) for row in self.env.cr.fetchall()}
        rest = []
        for query in (
            "SELECT count(*), coalesce(max(id), 0) FROM account_bank_statement",
            "SELECT count(*), coalesce(max(id), 0) FROM account_move",
            "SELECT count(*), coalesce(sum(debit), 0) FROM account_move_line",
            "SELECT count(*), 0 FROM ir_attachment"
            " WHERE res_model = 'account.bank.statement'",
            "SELECT count(*), 0 FROM account_journal"
            " WHERE bank_statements_source = 'file_import_oca'",
        ):
            self.env.cr.execute(query)
            rest.append(self.env.cr.fetchone())
        return lines, rest

    def check(self, data, card, expected, times=1, halfway=False, **options):
        """Expected: the journal, or the words of the refusal. After a refusal the books
        are looked at before anything is rolled back. Halfway: the refusal comes after
        something was written, and that is undone with the request."""
        before = self.books()
        savepoint = self.env.cr.savepoint()
        told, refusal = [], None
        try:
            with mute_logger(*QUIET):
                told = self.load(data, card, **options)
        except UserError as error:
            refusal = str(error)
        after = self.books()
        self.env.invalidate_all()
        savepoint.close(rollback=True)
        if halfway:
            self.assertNotEqual(after, before)
            after = self.books()
        if isinstance(expected, str):
            self.assertIsNotNone(refusal, f"placed: {after[0]}")
            self.assertIn(expected, refusal)
            self.assertEqual(after, before, "a refusal writes nothing")
            return refusal
        self.assertIsNone(refusal)
        new = {key: some for key, some in after[0].items() if key not in before[0]}
        amounts = [Decimal(amount) for amount in AMOUNTS]
        self.assertEqual(
            new, {expected.id: (len(amounts) * times, sum(amounts) * times)}
        )
        return "".join(told)


class AccountField:
    """The tests for a file that has a field for the account number"""

    def make(self, account, currency="EUR"):
        raise NotImplementedError

    def table(self, field, menu, right, other, **options):
        data = self.make(field, **options)
        for start, card, expected in (
            ("menu", None, menu),
            ("card of the right journal", self.right, right),
            ("card of another", self.other, other),
        ):
            with self.subTest(field=field, start=start, **options):
                self.check(data, card, expected)

    def test_no_number(self):
        """From the menu never, from a card on that journal"""
        for field in (*EMPTY, *PUNCTUATION):
            self.table(field, NO_NUMBER, self.right, self.other)
        # Also when there is only one journal to choose
        self.other.active = False
        self.check(self.make(None), None, NO_NUMBER)
        self.check(self.make("-"), None, NO_NUMBER)

    def test_a_part_or_an_unknown_number(self):
        for field in (*PARTS, *UNKNOWN):
            self.table(field, NOT_HERE, NOT_HERE, NOT_HERE)

    def test_the_whole_number(self):
        for field in WHOLE:
            self.table(field, self.right, self.right, DIFFERENT)

    def test_the_number_on_two_journals(self):
        self.give(self.right, FIRST)
        twin = self.journal("Twin", self.company, FIRST)
        self.table(FIRST, MORE, self.right, DIFFERENT)
        self.check(self.make(FIRST), twin, twin)
        text = self.check(self.make(FIRST), None, MORE)
        self.assertIn("Right", text)
        self.assertIn("Twin", text)

    def test_the_number_of_another_company(self):
        """Both are ticked, and this is not the current one"""
        self.right.active = False
        there = self.journal("There", self.other_company, FIRST)
        data = self.make(FIRST)
        self.check(data, None, NOT_HERE)
        self.check(data, self.other, NOT_HERE)
        self.check(data, there, there)
        self.check(data, None, there, company=self.other_company)
        # In both: that of the current company, or of the company of the card
        self.right.active = True
        self.check(data, None, self.right)
        self.check(data, None, there, company=self.other_company)
        self.check(data, there, there)

    def test_another_currency(self):
        self.right.currency_id = self.usd
        self.table(FIRST, CURRENCY, CURRENCY, DIFFERENT)
        self.table(FIRST, self.right, self.right, DIFFERENT, currency="USD")
        self.table(FIRST, self.right, self.right, DIFFERENT, currency="usd")
        self.table(None, NO_NUMBER, CURRENCY, self.other)

    def test_another_currency_in_another_company(self):
        """The currency of the journal, not that of the current company"""
        self.other_company.currency_id = self.usd
        self.right.active = False
        there = self.journal("There", self.other_company, FIRST)
        euro, dollar = self.make(FIRST), self.make(FIRST, currency="USD")
        self.check(euro, None, NOT_HERE)
        self.check(euro, there, CURRENCY)
        self.check(self.make(None), there, CURRENCY)
        self.check(dollar, None, NOT_HERE)
        self.check(dollar, there, there)
        self.check(self.make(None, currency="USD"), there, there)

    def test_one_number_and_two_currencies(self):
        dollars = self.journal("Dollars", self.company, FIRST, self.usd)
        euro, dollar = self.make(FIRST), self.make(FIRST, currency="USD")
        self.check(euro, None, self.right)
        self.check(euro, self.right, self.right)
        self.check(euro, dollars, DIFFERENT)
        self.check(dollar, None, dollars)
        self.check(dollar, dollars, dollars)
        self.check(dollar, self.right, DIFFERENT)
        more = self.journal("More", self.company, FIRST, self.usd)
        self.check(dollar, None, MORE)
        self.check(dollar, more, more)
        self.check(euro, None, self.right)

    def test_an_archived_journal(self):
        self.right.active = False
        self.table(FIRST, NOT_HERE, NOT_HERE, NOT_HERE)
        self.table(None, NO_NUMBER, NO_NUMBER, self.other)
        # Its number is on an open one as well
        again = self.journal("Again", self.company, FIRST)
        self.check(self.make(FIRST), None, again)

    def test_a_currency_that_is_a_wildcard(self):
        self.check(self.make(FIRST, currency="E_R"), None, "currency")
        self.check(self.make(FIRST, currency="eur"), None, self.right)

    def test_a_branch(self):
        """It uses the journals of its parent, and not the other way around"""
        branch = self.env["res.company"].create(
            {"name": "Branch", "parent_id": self.company.id}
        )
        user = new_test_user(
            self.env,
            login="pan_which_branch",
            groups="base.group_user,account.group_account_user",
            company_id=branch.id,
            company_ids=[Command.set((branch + self.company).ids)],
        )
        only = new_test_user(
            self.env,
            login="pan_only_branch",
            groups="base.group_user,account.group_account_user",
            company_id=branch.id,
            company_ids=[Command.set(branch.ids)],
        )
        own = self.journal("Own", branch, "BE43000000000101")
        here = {"user": user, "company": branch}
        self.check(self.make(FIRST), None, self.right, **here)
        self.check(self.make("BE43000000000101"), None, own, **here)
        # Without access to the parent itself: Odoo lets nobody book there
        nobody = {"user": only, "company": branch}
        self.check(self.make(FIRST), None, "'create' access", halfway=True, **nobody)
        self.check(
            self.make(FIRST), self.right, "'create' access", halfway=True, **nobody
        )
        self.check(self.make("BE43000000000101"), None, own, **nobody)
        self.check(self.make("7034"), self.right, NOT_HERE, **nobody)
        self.check(self.make(None, currency="USD"), self.right, CURRENCY, **nobody)
        parent = {"user": user, "company": self.company}
        self.check(self.make("BE43000000000101"), None, NOT_HERE, **parent)
        self.check(self.make("BE43000000000101"), own, own, **parent)
