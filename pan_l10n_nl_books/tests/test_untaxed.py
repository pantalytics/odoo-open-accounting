# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""A sale or a bill without a tax is on no return. The return names it."""

from datetime import date

from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import DutchBooksCommon


@tagged("post_install", "-at_install")
class TestUntaxed(DutchBooksCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.none = cls.env["account.tax"]
        cls.exempt = (
            cls.env["account.chart.template"]
            .with_company(cls.company)
            .ref("pan_btw_vrijgesteld")
        )

    def _account(self, code):
        account = self.env["account.account"].search([("code", "=like", f"{code}%")])
        self.assertTrue(account, code)
        return account[:1]

    def _entry(self, *lines, journal="misc", day=date(2026, 2, 10)):
        """lines: (account code or account, balance)"""
        entry = self.env["account.move"].create(
            {
                "date": day,
                "journal_id": self.company_data[f"default_journal_{journal}"].id,
                "line_ids": [
                    Command.create(
                        {
                            "account_id": (
                                self._account(account)
                                if isinstance(account, str)
                                else account
                            ).id,
                            "balance": balance,
                            "tax_ids": [Command.clear()],
                        }
                    )
                    for account, balance in lines
                ],
            }
        )
        entry.action_post()
        return entry

    def test_a_sale_without_a_tax(self):
        self._book("out_invoice", self.customer_nl, 100, self.tax["btw_21"])
        invoice = self._book("out_invoice", self.customer_nl, 1000, self.none)
        credit = self._book("out_refund", self.customer_nl, 200, self.none)
        later = self._book(
            "out_invoice", self.customer_nl, 5, self.none, date(2026, 4, 1)
        )
        statement = self._statement()
        self.assertFalse(statement.pan_ready)
        self.assertEqual(
            statement.pan_check_messages,
            f"- Sales without tax, not on this return: {invoice.name}, {credit.name} "
            "(800.00).",
        )
        self.assertNotIn(later.name, statement.pan_check_messages)
        line_1a = statement.line_ids.filtered(lambda ln: ln.code == "1a")
        self.assertEqual(line_1a.omzet, 100, "named, not counted")

        # With the tax it needed it is done.
        for move in invoice | credit:
            move.button_draft()
            move.invoice_line_ids.tax_ids = self.exempt
            move.action_post()
        statement.statement_update()
        statement.invalidate_recordset()
        self.assertTrue(statement.pan_ready, statement.pan_check_messages)

    def test_turnover_from_the_bank_or_the_till(self):
        bank = self.company_data["default_journal_bank"].default_account_id
        receivable = self.company_data["default_account_receivable"]
        from_bank = self._entry((bank, 50.0), ("8001", -50.0), journal="bank")
        till = self._entry((receivable, 30.0), ("8001", -30.0))
        statement = self._statement()
        self.assertIn(
            f"not on this return: {from_bank.name}, {till.name} (80.00).",
            statement.pan_check_messages,
        )

    def test_entries_that_have_no_tax(self):
        """Nothing here is for a bookkeeper to look at"""
        bank = self.company_data["default_journal_bank"].default_account_id
        receivable = self.company_data["default_account_receivable"]
        self._entry(("4001", 3000.0), (bank, -3000.0))  # wages
        self._entry(("4630", 12.0), (bank, -12.0), journal="bank")  # bank charges
        self._entry(("4820", 100.0), ("0", -100.0))  # depreciation
        self._entry(("8001", 400.0), ("1405", -400.0))  # to a later period
        self._entry(("8920", -3.0), (receivable, 3.0))  # exchange difference
        self._entry(
            (receivable, 700.0),
            ("8001", -900.0),
            (self.company.get_unaffected_earnings_account(), 200.0),
        )  # opening balance
        self._book("in_invoice", self.vendor_nl, 80, self.none)  # an insurance
        self._book("out_invoice", self.customer_nl, 10, self.exempt)
        statement = self._statement()
        self.assertTrue(statement.pan_ready, statement.pan_check_messages)

    def test_a_bill_that_should_have_one(self):
        abroad = self._book("in_invoice", self.vendor_de, 300, self.none)
        self._book(
            "in_invoice", self.vendor_nl, 40, self.tax["btw_21_buy"], date(2025, 5, 1)
        )
        forgotten = self._book("in_invoice", self.vendor_nl, 415, self.none)
        # A line without VAT next to one with it: somebody chose that.
        mixed = self._book("in_invoice", self.vendor_nl, 60, self.tax["btw_21_buy"])
        mixed.button_draft()
        mixed.invoice_line_ids = [
            Command.create({"name": "Tourist tax", "price_unit": 5, "tax_ids": False})
        ]
        mixed.action_post()
        statement = self._statement()
        self.assertEqual(
            statement.pan_check_messages,
            f"- Bills without tax: {abroad.name}, {forgotten.name} (715.00).",
        )

    def test_entered_after_the_return_was_posted(self):
        """Named once in the next return, and not what the first one named"""
        known = self._book("out_invoice", self.customer_nl, 10, self.none)
        first = self._statement()
        first.post()
        self.assertEqual(first.pan_untaxed_move_ids, known)
        late = self._book("out_invoice", self.customer_nl, 90, self.none)

        def following(start, end):
            statement = self.env["l10n.nl.vat.statement"].create(
                {"from_date": start, "to_date": end}
            )
            statement.statement_update()
            return statement

        second = following(date(2026, 4, 1), date(2026, 6, 30))
        self.assertEqual(
            second.pan_check_messages,
            "- Sales without tax from before this period, on no return: "
            f"{late.name} (90.00).",
        )
        second.post()
        self.assertIn(late.name, second.pan_check_messages, "kept on what was filed")
        third = following(date(2026, 7, 1), date(2026, 9, 30))
        self.assertTrue(third.pan_ready, third.pan_check_messages)
        third.unlink()
        second.reset()
        self.assertFalse(second.pan_untaxed_move_ids)
        self.assertIn(late.name, second.pan_check_messages)

    def test_cash_basis(self):
        transition = self._account("1405")
        transition.reconcile = True
        tax = self.tax["btw_21"].copy(
            {
                "name": "21% on payment",
                "tax_exigibility": "on_payment",
                "cash_basis_transition_account_id": transition.id,
            }
        )
        self.company.tax_exigibility = True
        self.company.account_cash_basis_base_account_id = self._account("8001")
        invoice = self._book("out_invoice", self.customer_nl, 100, tax)
        self.env["account.payment.register"].with_context(
            active_model="account.move", active_ids=invoice.ids
        ).create({"payment_date": date(2026, 2, 20)})._create_payments()
        statement = self._statement()
        self.assertNotIn("without tax", statement.pan_check_messages or "")

    def test_within_a_fiscal_unit(self):
        sister = self.env["res.company"].create({"name": "Sister"})
        invoice = self._book("out_invoice", sister.partner_id, 100, self.none)
        statement = self._statement()
        self.assertIn(invoice.name, statement.pan_check_messages)
        sister.country_id = self.env.ref("base.nl")
        statement.write(
            {
                "multicompany_fiscal_unit": True,
                "fiscal_unit_company_ids": [Command.set(sister.ids)],
            }
        )
        statement.invalidate_recordset()
        self.assertTrue(statement.pan_ready, statement.pan_check_messages)


@tagged("post_install", "-at_install")
class TestUpToDate(DutchBooksCommon):
    def test_posted_after_update(self):
        """OCA links it to the return at Post, without its amounts"""
        self._book("out_invoice", self.customer_nl, 100, self.tax["btw_21"])
        statement = self._statement()
        self.assertTrue(statement.pan_ready, statement.pan_check_messages)
        late = self._book("out_invoice", self.customer_nl, 1000, self.tax["btw_21"])
        statement.invalidate_recordset()
        self.assertEqual(
            statement.pan_check_messages, "- Entries changed. Press Update."
        )
        for button in (statement.post, statement.pan_confirm_post):
            with self.assertRaisesRegex(UserError, "Press Update"):
                button()
        self.assertFalse(late.l10n_nl_vat_statement_id)
        statement.statement_update()
        statement.invalidate_recordset()
        self.assertTrue(statement.pan_ready, statement.pan_check_messages)
        statement.post()
        line_1a = statement.line_ids.filtered(lambda ln: ln.code == "1a")
        self.assertEqual((line_1a.omzet, line_1a.btw), (1100, 231))

    def test_an_older_entry_added_after_update(self):
        self._book(
            "out_invoice", self.customer_nl, 70, self.tax["btw_21"], date(2025, 12, 1)
        )
        self._book_quarter()
        statement = self._statement()
        self.assertTrue(statement.pan_ready, statement.pan_check_messages)
        statement.add_all_undeclared_invoices()
        statement.invalidate_recordset()
        self.assertIn("Press Update", statement.pan_check_messages)
        statement.statement_update()
        statement.invalidate_recordset()
        self.assertTrue(statement.pan_ready, statement.pan_check_messages)

    def test_draft_invoices(self):
        draft = self._book("out_invoice", self.customer_nl, 100, self.tax["btw_21"])
        again = draft.copy({"invoice_date": draft.invoice_date})
        draft.button_draft()
        bill = self._book("in_invoice", self.vendor_nl, 100, self.tax["btw_21_buy"])
        bill.button_draft()
        later = self._book(
            "out_invoice",
            self.customer_de,
            5,
            self.tax["btw_X0_producten"],
            date(2026, 4, 1),
        )
        later.button_draft()
        statement = self._statement()
        self.assertEqual(
            statement.pan_check_messages,
            "- Draft invoices and bills, not on this return: Bakkerij Jansen, "
            "Kantoorhuis.",
        )
        (draft | again | bill).button_cancel()
        statement.invalidate_recordset()
        self.assertTrue(statement.pan_ready, statement.pan_check_messages)
