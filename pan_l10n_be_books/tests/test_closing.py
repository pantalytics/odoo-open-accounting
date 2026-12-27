# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""Closing: the entry, the lock, and back to draft."""

from datetime import date

from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import FEBRUARY, SALE, BelgianBooksCommon


@tagged("post_install", "-at_install")
class TestClosing(BelgianBooksCommon):
    def _balance(self, prefix, day=date(2026, 3, 31)):
        """What is on the accounts with this code"""
        items = self.env["account.move.line"].search(
            [
                ("company_id", "=", self.company.id),
                ("account_id.code", "=like", f"{prefix}%"),
                ("parent_state", "=", "posted"),
                ("date", "<=", day),
            ]
        )
        return round(sum(items.mapped("balance")), 2)

    def _to_pay(self, day=date(2026, 3, 31)):
        return -self._balance("4512", day), self._balance("4112", day)

    def _vat_accounts(self, day=date(2026, 3, 31)):
        return round(
            sum(self._balance(code, day) for code in ("411", "451"))
            - self._balance("4112", day)
            - self._balance("4512", day),
            2,
        )

    def test_entry_moves_the_vat_to_the_current_account(self):
        ledger = self._quarter()
        vat_return = self._make()
        self.assertTrue(self._vat_accounts())
        vat_return._close()
        self.assertEqual(vat_return.state, "closed")
        self.assertEqual(vat_return.closing_move_id.date, date(2026, 3, 31))
        self.assertEqual(self._vat_accounts(), 0)
        self.assertEqual(self._to_pay(), (float(ledger.balance), 0))
        self.assertEqual(self.company.tax_lock_date, date(2026, 3, 31))

    def test_entry_when_the_state_owes(self):
        self._book("in_invoice", [(1000, "VAT-IN-V83-21")])
        self._make()._close()
        self.assertEqual(self._to_pay(), (0, 210))
        self.assertEqual(self._vat_accounts(), 0)

    def test_nothing_in_the_period(self):
        vat_return = self._make()
        vat_return._close()
        self.assertFalse(vat_return.closing_move_id)
        self.assertEqual(vat_return.state, "closed")

    def test_reverse_charge_credit_note_clears(self):
        """Its VAT is on the accounts and on no grid; both sides are equal"""
        self._book("in_invoice", [(1000, "VAT-IN-V81-21-EU")], partner=self.vendor_de)
        self._book("in_refund", [(300, "VAT-IN-V81-21-EU")], partner=self.vendor_de)
        vat_return = self._make()
        self.assertFalse(vat_return.blocking)
        vat_return._close()
        self.assertEqual(self._balance("411"), 0)
        self.assertEqual(self._balance("451"), 0)

    def test_locked(self):
        self._quarter()
        self._make()._close()
        late = self._book("out_invoice", [(50, SALE[21])])
        self.assertGreater(late.date, date(2026, 3, 31))

    def test_back_to_draft(self):
        self._quarter()
        self.company.tax_lock_date = date(2025, 12, 31)
        vat_return = self._make()
        before = self._amounts(vat_return)
        vat_return._close()
        entry = vat_return.closing_move_id
        vat_return.action_draft()
        self.assertEqual(entry.state, "cancel")
        self.assertEqual(self.company.tax_lock_date, date(2025, 12, 31))
        self.assertFalse(vat_return.xml_file)
        self.assertEqual(self._amounts(vat_return), before)
        vat_return._close()
        self.assertEqual(self._vat_accounts(), 0)
        self.assertEqual(self._amounts(vat_return), before)

    def test_back_to_draft_in_a_hashed_journal(self):
        """The entry stays, its reversal takes it back"""
        self._quarter()
        vat_return = self._make()
        vat_return._closing_journal().restrict_mode_hash_table = True
        vat = self._vat_accounts()
        vat_return._close()
        entry = vat_return.closing_move_id
        self.assertTrue(entry.inalterable_hash)
        vat_return.action_draft()
        self.assertEqual(entry.state, "posted")
        self.assertEqual(self._vat_accounts(), vat)
        self.assertEqual(self._to_pay(), (0, 0))
        self.assertFalse(vat_return.warnings)
        vat_return._close()
        self.assertEqual(self._vat_accounts(), 0)

    def test_only_the_last_one_goes_back(self):
        self._quarter()
        first, second = self._make(), self._make("2q")
        first._close()
        second._close()
        with self.assertRaisesRegex(UserError, "2026/Q2"):
            first.action_draft()

    def test_paid_entry_does_not_go_back(self):
        self._quarter()
        vat_return = self._make()
        vat_return._close()
        entry = vat_return.closing_move_id
        line = entry.line_ids.filtered(lambda ln: ln.account_id.code[:4] == "4512")
        bank = self.company_data["default_journal_bank"].default_account_id
        payment = self.env["account.move"].create(
            {
                "date": date(2026, 4, 20),
                "journal_id": self.company_data["default_journal_misc"].id,
                "line_ids": [
                    (0, 0, {"account_id": line.account_id.id, "debit": -line.balance}),
                    (0, 0, {"account_id": bank.id, "credit": -line.balance}),
                ],
            }
        )
        payment.action_post()
        (line | payment.line_ids[:1]).reconcile()
        with self.assertRaisesRegex(UserError, "matched with a payment"):
            vat_return.action_draft()
        self.assertEqual(vat_return.state, "closed")

    def test_somebody_books_while_another_looks(self):
        self._quarter()
        vat_return = self._make()
        self._book("out_invoice", [(1, SALE[21])])
        with self.assertRaisesRegex(UserError, "Press Update"):
            vat_return.action_close()
        vat_return.action_update()
        self.assertTrue(vat_return._close() is None and vat_return.closing_move_id)

    def test_closed_twice(self):
        self._quarter()
        vat_return = self._make()
        vat_return._close()
        with self.assertRaisesRegex(UserError, "is closed"):
            vat_return._close()
        with self.assertRaisesRegex(UserError, "is closed"):
            vat_return.action_update()

    def test_closed_one_stays(self):
        """Its amounts are what was filed, whatever happens to the entries"""
        self._quarter()
        vat_return = self._make()
        vat_return._close()
        amounts = self._amounts(vat_return)
        for change in ({"year": 2027}, {"period": "2q"}, {"include_earlier": True}):
            with self.assertRaises(UserError):
                vat_return.write(change)
        with self.assertRaises(UserError):
            vat_return.unlink()
        with self.assertRaises(UserError):
            vat_return.copy()
        self.assertEqual(self._amounts(vat_return), amounts)

    def test_wizard_asks_first(self):
        self._book("out_invoice", [(500, SALE[21])], post=False)
        vat_return = self._make()
        action = vat_return.action_close()
        self.assertEqual(vat_return.state, "draft")
        wizard = self.env[action["res_model"]].browse(action["res_id"])
        self.assertIn("Draft invoices", wizard.messages)
        # Another point came up while the person was reading
        self._book("out_invoice", [(5, SALE[21])], FEBRUARY, post=False)
        vat_return.invalidate_recordset()
        with self.assertRaisesRegex(UserError, "look again"):
            wizard.confirm()
        self.env[action["res_model"]].create({"return_id": vat_return.id}).confirm()
        self.assertEqual(vat_return.state, "closed")
        self.assertIn("Draft invoices", vat_return.open_when_closed)

    def test_entry_by_hand_with_a_grid(self):
        """A regularization: an entry on the VAT account with grid 61 or 62"""
        tag = self.env["account.account.tag"].search(
            [("name", "=", "62"), ("country_id.code", "=", "BE")]
        )
        account = self._tax("VAT-IN-V81-21").invoice_repartition_line_ids.account_id
        self.env["account.move"].create(
            {
                "date": FEBRUARY,
                "journal_id": self.company_data["default_journal_misc"].id,
                "line_ids": [
                    (
                        0,
                        0,
                        {
                            "account_id": account.id,
                            "debit": 40,
                            "tax_tag_ids": [(6, 0, tag.ids)],
                        },
                    ),
                    (
                        0,
                        0,
                        {
                            "account_id": self.company_data[
                                "default_account_revenue"
                            ].id,
                            "credit": 40,
                        },
                    ),
                ],
            }
        ).action_post()
        vat_return = self._make()
        self.assertEqual(self._amounts(vat_return), {"62": 40, "72": 40})
        self.assertFalse(vat_return.blocking)
        vat_return._close()
        self.assertEqual(self._to_pay(), (0, 40))
        self.assertEqual(self._vat_accounts(), 0)

    def test_closing_entry_goes_back_with_the_return_only(self):
        self._quarter()
        vat_return = self._make()
        vat_return._close()
        entry = vat_return.closing_move_id
        for method in (entry.button_draft, entry.button_cancel):
            with self.assertRaises(UserError):
                method()
        with self.assertRaises(UserError):
            entry.unlink()
        vat_return.action_draft()
        self.assertEqual(entry.state, "cancel")

    def test_vat_of_the_one_stop_shop_stays(self):
        """It is on the same accounts, and on another return"""
        if "l10n_eu_oss" not in self.env["ir.module.module"]._installed():
            self.skipTest("l10n_eu_oss is not installed")
        self.company._map_eu_taxes()
        tax = self.env["account.tax"].search(
            [
                ("company_id", "=", self.company.id),
                (
                    "repartition_line_ids.tag_ids",
                    "in",
                    self.env.ref("l10n_eu_oss.tag_oss").ids,
                ),
                ("type_tax_use", "=", "sale"),
            ],
            limit=1,
        )
        self._book("out_invoice", [(100, SALE[21])])
        invoice = self._book("out_invoice", [(1000, SALE[21])], post=False)
        invoice.invoice_line_ids.tax_ids = tax
        invoice.action_post()
        vat_return = self._make()
        self.assertFalse(vat_return.blocking)
        vat_return._close()
        self.assertEqual(self._to_pay(), (21, 0))
        self.assertEqual(self._vat_accounts(), -invoice.amount_tax)

    def test_marked_as_filed_by_mistake(self):
        self._quarter()
        vat_return = self._make()
        vat_return._close()
        vat_return.action_file()
        vat_return.action_not_filed()
        self.assertEqual((vat_return.state, vat_return.filed_on), ("closed", False))
        self.assertFalse(vat_return.can_correct)
        vat_return.action_file()
        vat_return.intervat_reference = "0123-456"
        with self.assertRaisesRegex(UserError, "0123-456"):
            vat_return.action_not_filed()

    def test_next_default_period(self):
        self._make()._close()
        vat_return = self.Return.with_context(
            default_company_id=self.company.id
        ).create({})
        self.assertEqual((vat_return.year, vat_return.period), (2026, "2q"))
