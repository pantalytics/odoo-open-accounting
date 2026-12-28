# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

import base64

from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import new_test_user
from odoo.tools import mute_logger

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

from .coda import FIRST, SECOND, figures


class CodaCommon(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        eur = cls.env.ref("base.EUR")
        eur.active = True
        cls.company.currency_id = eur
        cls.first = cls.company_data["default_journal_bank"]
        cls.second = cls.first.copy({"name": "Second bank"})
        cls.set_account(cls.first, FIRST)
        cls.set_account(cls.second, SECOND)
        cls.bookkeeper = new_test_user(
            cls.env,
            login="pan_coda",
            groups="base.group_user,account.group_account_user",
            company_id=cls.company.id,
            company_ids=[Command.set(cls.company.ids)],
        )

    @classmethod
    def set_account(cls, journal, number):
        journal.bank_account_id = cls.env["res.partner.bank"].create(
            {"acc_number": number, "partner_id": cls.company.partner_id.id}
        )

    def wizard(self, data, name="statement.coda", **context):
        data = data if isinstance(data, bytes) else data.encode()
        return (
            self.env["account.statement.import"]
            .with_user(self.bookkeeper)
            .with_company(self.company)
            .with_context(**context)
            .create(
                {"statement_file": base64.b64encode(data), "statement_filename": name}
            )
        )

    def load(self, data, name="statement.coda", **context):
        """The new transactions, and what the bookkeeper is told"""
        result = self.wizard(data, name, **context)._import_file()
        found = self.env["account.bank.statement"].browse(result["statement_ids"])
        return found.line_ids.sorted("id"), result["notifications"]

    def load_all(self, text, **context):
        """A file that is right and new: what is in the books is what the bank says"""
        lines, told = self.load(text, **context)
        said = [one for one in figures(text) if one["moves"]]
        for one in said:
            self.assertEqual(one["old"] + sum(one["moves"]), one["new"])
            self.assertEqual(one["credit"] - one["debit"], sum(one["moves"]))
        statements = lines.statement_id.sorted("id")
        self.assertEqual(
            sorted(
                (one["old"], one["new"], sum(one["moves"]), one["account"][-12:])
                for one in said
            ),
            sorted(
                (
                    round(st.balance_start * 1000),
                    round(st.balance_end_real * 1000),
                    round(sum(st.line_ids.mapped("amount")) * 1000),
                    st.journal_id.bank_account_id.sanitized_acc_number[-12:],
                )
                for st in statements
            ),
        )
        for st in statements:
            self.assertTrue(st.is_complete)
        return lines, told

    def refused(self, data, name="statement.coda", **context):
        before = self.booked(self.first), self.booked(self.second)
        with (
            self.assertRaises(UserError) as error,
            mute_logger(
                "odoo.addons.account_statement_import_camt.wizard."
                "account_statement_import"
            ),
            self.cr.savepoint(),
        ):
            self.load(data, name, **context)
        self.assertEqual(before, (self.booked(self.first), self.booked(self.second)))
        text = str(error.exception)
        self.assertGreater(len(text), 15, "it says something")
        for word in ("Traceback", "NoneType", "codec", "object has", "invalid lit"):
            self.assertNotIn(word, text)
        return text

    def booked(self, journal):
        return sorted(
            self.env["account.bank.statement.line"]
            .search([("journal_id", "=", journal.id)])
            .mapped("amount")
        )
