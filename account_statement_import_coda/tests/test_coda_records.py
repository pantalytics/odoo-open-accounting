# Copyright 2026 Pantalytics B.V.
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl.html).

"""The sample file, damaged and changed"""

import base64

from odoo.exceptions import UserError
from odoo.tests.common import TransactionCase
from odoo.tools.misc import file_open

from ..wizard.coda_parser import CodaParser, DamagedFile, structured_communication


class TestCodaRecords(TransactionCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        path = "account_statement_import_coda/test_coda_file/"
        with file_open(path + "Ontvangen_CODA.2012-01-11-18.59.15.txt", "rb") as file:
            cls.sample = file.read()

    def parse(self, data):
        wizard = self.env["account.statement.import"].create(
            {"statement_file": base64.b64encode(data), "statement_filename": "a.coda"}
        )
        return wizard._parse_file(data)

    def test_damaged(self):
        lines = self.sample.splitlines(keepends=True)
        for n in range(1, len(lines)):
            with self.subTest(n=n):
                with self.assertRaisesRegex(UserError, "damaged"):
                    self.parse(b"".join(lines[:n] + lines[n + 1 :]))
        with self.assertRaises(DamagedFile):
            CodaParser().parse(self.sample.replace(b"9      ", b"5      "))
        with self.assertRaisesRegex(UserError, "damaged"):
            self.parse(self.sample.replace(b"1393080", b"1393081"))

    def test_two_accounts(self):
        """Everything ended up on the first account"""
        other = self.sample.replace(b"BE46737018594236", b"BE68539007547034")
        found = self.parse(self.sample + other + self.sample)
        self.assertEqual(
            [(currency, number, len(some)) for currency, number, some in found],
            [("EUR", "BE46737018594236", 2), ("EUR", "BE68539007547034", 1)],
        )

    def test_details(self):
        """The details of the two loans, or the loan when they do not add up to it"""
        amounts = [-435, 3044.45, -419.92, -59.12, -419.92, -59.12, 63.74]
        [(_currency, _number, [vals])] = self.parse(self.sample)
        self.assertEqual([line["amount"] for line in vals["transactions"]], amounts)
        self.assertIn("737-6543210-21", vals["transactions"][2]["payment_ref"])
        changed = self.sample.replace(b"000000000419920", b"000000000419930", 1)
        [(_currency, _number, [vals])] = self.parse(changed)
        amounts[2:4] = [-479.04]
        self.assertEqual([line["amount"] for line in vals["transactions"]], amounts)

    def test_structured_communication(self):
        self.assertEqual(
            structured_communication("101240283842818"), "+++240/2838/42818+++"
        )
        self.assertEqual(
            structured_communication("100RF18539007547034 "), "RF18539007547034"
        )
        self.assertNotIn(
            "+++", structured_communication("113" + "6703230000002371" * 3)
        )
