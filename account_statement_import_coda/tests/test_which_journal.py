# Copyright 2026 Pantalytics B.V.
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl.html).

"""On which journal a statement is booked, with this module alone. The amounts of the
sample file were added up by hand from its records."""

import base64
import re

from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase
from odoo.tools.misc import file_open

NUMBER, OTHER = b"BE46737018594236", "BE68539007547034"
TRANSACTIONS, MOVED = 7, 1715.11


class TestWhichJournal(TransactionCase):
    # At install, so without what another module makes of it: pan_l10n_be_coda has its
    # own tests, and refuses this sample because its balances do not add up
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.eur, cls.usd = cls.env.ref("base.EUR"), cls.env.ref("base.USD")
        (cls.eur + cls.usd).active = True
        cls.companies = cls.env["res.company"].create(
            [
                {"name": name, "currency_id": cls.eur.id}
                for name in ("Company", "Other company")
            ]
        )
        cls.company, cls.other_company = cls.companies
        for company in cls.companies:
            cls.env["account.chart.template"].try_loading(
                "generic_coa", company=company, install_demo=False
            )
        cls.companies.currency_id = cls.eur
        cls.env["account.journal"].search(
            [("type", "=", "bank"), ("company_id", "in", cls.companies.ids)]
        ).active = False
        cls.env.user.company_ids += cls.companies
        cls.right = cls.journal("Right", cls.company, NUMBER.decode())
        cls.other = cls.journal("Other", cls.company, OTHER)
        path = "account_statement_import_coda/test_coda_file/"
        with file_open(path + "Ontvangen_CODA.2012-01-11-18.59.15.txt", "rb") as file:
            cls.sample = file.read()

    @classmethod
    def journal(cls, name, company, number, currency=False):
        Bank = cls.env["res.partner.bank"].with_context(active_test=False)
        partner = company.partner_id
        bank = Bank.search(
            [("partner_id", "=", partner.id), ("sanitized_acc_number", "=", number)]
        ) or Bank.create({"acc_number": number, "partner_id": partner.id})
        return cls.env["account.journal"].create(
            {
                "name": name,
                "code": f"W{name[:4]}",
                "type": "bank",
                "company_id": company.id,
                "currency_id": currency and currency.id,
                "bank_account_id": bank.id,
            }
        )

    def make(self, number, currency=b"EUR"):
        """The sample with another account number, in the place of the old one"""
        number = number.encode().ljust(len(NUMBER))
        self.assertEqual(len(number), len(NUMBER))
        data = self.sample.replace(NUMBER, number)
        return re.sub(
            rb"(?m)^([18].{4}" + re.escape(number) + rb" *)EUR",
            lambda found: found[1] + currency,
            data,
        )

    def check(self, data, card, expected):
        Line = self.env["account.bank.statement.line"]
        before, savepoint = Line.search([]), self.env.cr.savepoint()
        refusal = ""
        wizard = (
            self.env["account.statement.import"]
            .with_context(
                allowed_company_ids=self.companies.ids, journal_id=card and card.id
            )
            .create(
                {
                    "statement_file": base64.b64encode(data),
                    "statement_filename": "a.coda",
                }
            )
        )
        try:
            wizard._import_file()
        except UserError as error:
            refusal = str(error)
        new = Line.search([]) - before
        journals, amounts = new.journal_id, new.mapped("amount")
        self.env.invalidate_all()
        savepoint.close(rollback=True)
        if isinstance(expected, str):
            self.assertFalse(new)
            self.assertIn(expected, refusal)
        else:
            self.assertEqual(refusal, "")
            self.assertEqual(journals, expected)
            self.assertEqual(len(amounts), TRANSACTIONS)
            self.assertAlmostEqual(sum(amounts), MOVED, 2)

    def test_no_number(self):
        for field in ("", "-", ".", "/", "_", "______", "%", "NOTPROVIDED"):
            with self.subTest(field=field):
                data = self.make(field)
                self.check(data, None, "no bank account number")
                self.check(data, self.right, self.right)
                self.check(data, self.other, self.other)

    def test_part_of_a_number(self):
        for field in ("0", "BE", "BE46", "4236", "BE4673701859423", "BE43000000000101"):
            with self.subTest(field=field):
                for card in (None, self.right, self.other):
                    self.check(self.make(field), card, "There is no bank journal with")

    def test_the_whole_number(self):
        for field in (NUMBER.decode(), "be46737018594236", "737018594236"):
            with self.subTest(field=field):
                self.check(self.make(field), None, self.right)
                self.check(self.make(field), self.right, self.right)
                self.check(self.make(field), self.other, "is that of: Right")

    def test_two_journals(self):
        twin = self.journal("Twin", self.company, NUMBER.decode())
        self.check(self.sample, None, "Right, Twin")
        self.check(self.sample, self.right, self.right)
        self.check(self.sample, twin, twin)
        twin.active = False
        there = self.journal("Dollars", self.company, NUMBER.decode(), self.usd)
        self.check(self.sample, None, self.right)
        dollars = self.make(NUMBER.decode(), b"USD")
        self.assertNotEqual(dollars, self.sample)
        self.check(dollars, None, there)
        self.check(self.sample, there, "is that of: Right")

    def test_another_company_and_currency(self):
        there = self.journal("There", self.other_company, NUMBER.decode())
        self.check(self.sample, None, self.right)
        self.check(self.sample, there, there)
        self.right.active = False
        self.check(self.sample, None, "There is no bank journal with")
        self.check(self.sample, self.right, "There is no bank journal with")
        self.check(self.make(""), self.right, "no bank account number")
        there.active = False
        there = self.journal("Dollars", self.other_company, NUMBER.decode(), self.usd)
        self.check(self.sample, there, "not the currency of the journal")
        self.check(self.make(""), there, "not the currency of the journal")

    def test_one_statement_without_a_number(self):
        for data in (
            self.sample + self.make(""),
            self.make("-") + self.sample,
        ):
            for card in (None, self.right, self.other):
                self.check(data, card, "one: 2012/135")
