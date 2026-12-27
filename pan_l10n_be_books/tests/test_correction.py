# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""A filed return is replaced until its deadline; after that the next return has it."""

from datetime import date, datetime

from freezegun import freeze_time

from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged

from .common import FEBRUARY, SALE, BelgianBooksCommon


@tagged("post_install", "-at_install")
@freeze_time("2026-04-10")
class TestCorrection(BelgianBooksCommon):
    def setUp(self):
        super().setUp()
        # The clock of the database, which lock exceptions look at
        self.patch(self.env.cr, "now", lambda: datetime(2026, 4, 10))
        self.ledger = self._quarter()
        self.filed = self._make()
        self.filed._close()
        self.filed.action_file()
        self.filed.intervat_reference = "0123-456"

    def _correct(self):
        return self.Return.browse(self.filed.action_correct()["res_id"])

    def test_replaces_the_whole_return(self):
        """Amounts of the whole period, entry of the difference only"""
        correction = self._correct()
        self._assert_ledger(correction, self.ledger)
        self._book("out_invoice", [(80, SALE[21])])
        self.ledger.sale(80, 21)
        correction.action_update()
        self._assert_ledger(correction, self.ledger)
        correction._close()
        due = correction.closing_move_id.line_ids.filtered(
            lambda ln: ln.account_id.code[:4] == "4512"
        )
        self.assertEqual(due.credit, 16.8)
        self.assertIn(b"0123-456", correction._xml())
        self.assertEqual(correction.name, "2026/Q1 (1)")

    def test_less_vat_than_before(self):
        correction = self._correct()
        self._book("out_refund", [(100, SALE[21])])
        correction.action_update()
        correction._close()
        entry = correction.closing_move_id
        self.assertEqual(
            sum(entry.line_ids.mapped("balance")), 0, "The entry is balanced"
        )
        codes = {ln.account_id.code[:4]: ln.balance for ln in entry.line_ids}
        self.assertEqual(codes["4512"], 21, "Less to pay, not something to get")

    def test_period_is_open_to_who_corrects_only(self):
        other = self._create_accountant("colleague")
        correction = self._correct()
        mine = self._book("out_invoice", [(10, SALE[21])])
        self.assertEqual(mine.date, date(2026, 2, 10))
        colleague = self.env(user=other)["account.move"]
        theirs = colleague.browse(
            self._book("out_invoice", [(10, SALE[21])], post=False).id
        )
        theirs.action_post()
        self.assertGreater(theirs.date, date(2026, 3, 31))
        correction.action_update()
        correction._close()
        after = self._book("out_invoice", [(10, SALE[21])])
        self.assertGreater(after.date, date(2026, 3, 31))

    def _create_accountant(self, login):
        return self.env["res.users"].create(
            {
                "name": login,
                "login": login,
                "company_id": self.company.id,
                "company_ids": [(6, 0, self.company.ids)],
                "group_ids": [(6, 0, self.env.ref("account.group_account_user").ids)],
            }
        )

    def _on(self, prefix):
        items = self.env["account.move.line"].search(
            [
                ("company_id", "=", self.company.id),
                ("account_id.code", "=like", f"{prefix}%"),
                ("parent_state", "=", "posted"),
            ]
        )
        return round(sum(items.mapped("balance")), 2)

    def test_current_account_is_what_the_return_says(self):
        """Also when there was something to pay first, and something to get later"""
        correction = self._correct()
        bill = self._book("in_invoice", [(9000, "VAT-IN-V81-21")])
        correction.action_update()
        correction._close()
        self.assertGreater(correction.amount_to_receive, 0)
        self.assertEqual(self._on("4512"), 0)
        self.assertEqual(self._on("4112"), correction.amount_to_receive)
        correction.action_file()
        again = self.Return.browse(correction.action_correct()["res_id"])
        bill.button_draft()
        again.action_update()
        again._close()
        self.assertEqual(self._on("4512"), -self.filed.amount_to_pay)
        self.assertEqual(self._on("4112"), 0)

    def test_same_accounts_on_the_tax_groups(self):
        """Tax groups with the VAT accounts themselves: nothing is booked twice"""
        self._correct()._close()
        vat = self._tax("VAT-OUT-21-L").invoice_repartition_line_ids.account_id
        self.filed._tax_groups().write({"tax_payable_account_id": vat.id})
        following = self._make("2q")
        with freeze_time("2026-07-02"):
            following._close()
        self.assertFalse(following.closing_move_id)

    def test_entry_with_another_date(self):
        """The most ordinary correction: it belongs in the next quarter"""
        invoice = self._book("out_invoice", [(70, SALE[21])], post=False)
        correction = self._correct()
        invoice.action_post()
        correction.action_update()
        correction._close()
        correction.action_file()
        again = self.Return.browse(correction.action_correct()["res_id"])
        invoice.button_draft()
        invoice.write({"invoice_date": date(2026, 4, 2), "date": date(2026, 4, 2)})
        invoice.action_post()
        again.action_update()
        self._assert_ledger(again, self.ledger)
        again._close()
        self.assertFalse(again.warnings)
        self.assertEqual(
            self._amounts(self._make("2q")), {"03": 70, "54": 14.7, "71": 14.7}
        )

    def test_added_entry_is_free_when_the_correction_is_deleted(self):
        correction = self._correct()
        bill = self._book("in_invoice", [(1000, "VAT-IN-V81-21")])
        correction.action_update()
        correction._close()
        self.assertEqual(bill.pan_be_vat_return_id, correction)
        correction.action_draft()
        correction.unlink()
        self.assertFalse(bill.pan_be_vat_return_id)
        following = self._make("2q")
        self.assertIn(bill.name, following.warnings)
        self.assertNotIn("changed after closing", following.warnings)
        following.include_earlier = True
        self.assertEqual(self._amounts(following), {"81": 1000, "59": 210, "72": 210})

    def test_choices_for_the_file_stay(self):
        following = self._make("2q")
        choices = ("ask_restitution", "ask_payment", "client_listing_nihil")
        following.write(dict.fromkeys(choices, True))
        with freeze_time("2026-07-02"):
            following._close()
            following.action_file()
            correction = self.Return.browse(following.action_correct()["res_id"])
        self.assertTrue(correction.ask_restitution)
        self.assertTrue(correction.ask_payment)
        self.assertTrue(correction.client_listing_nihil)

    def test_lock_date_changes_meanwhile(self):
        """Odoo then makes the exceptions of the company again"""
        correction = self._correct()
        self.company.tax_lock_date = date(2026, 4, 5)
        self.assertEqual(self._book("out_invoice", [(10, SALE[21])]).date, FEBRUARY)
        correction.unlink()
        late = self._book("out_invoice", [(10, SALE[21])])
        self.assertGreater(late.date, date(2026, 4, 5))

    def test_given_up(self):
        """Deleting the correction locks the period again"""
        self._correct().unlink()
        late = self._book("out_invoice", [(10, SALE[21])])
        self.assertGreater(late.date, date(2026, 3, 31))
        self.assertEqual(self.filed.state, "filed")

    def test_back_to_draft_and_again(self):
        correction = self._correct()
        self._book("out_invoice", [(80, SALE[21])])
        correction.action_update()
        correction._close()
        amounts = self._amounts(correction)
        correction.action_draft()
        self.assertEqual(self._amounts(correction), amounts)
        self._book("out_invoice", [(20, SALE[21])])
        correction.action_update()
        correction._close()
        correction.action_file()
        self.ledger.sale(80, 21)
        self.ledger.sale(20, 21)
        self._assert_ledger(correction, self.ledger)
        # And the correction can be corrected
        again = self.Return.browse(correction.action_correct()["res_id"])
        self.assertEqual(again.name, "2026/Q1 (2)")
        self._assert_ledger(again, self.ledger)
        again._close()
        self.assertFalse(again.closing_move_id, "There is no difference to book")

    def test_filed_on(self):
        self.assertEqual(self.filed.filed_on, date(2026, 4, 10))
        self.assertTrue(self.filed.can_correct)
        with self.assertRaises(ValidationError):
            self.filed.filed_on = date(2027, 1, 1)

    def test_one_at_a_time(self):
        first = self._correct()
        self.assertEqual(self._correct(), first)
        with self.assertRaises(UserError):
            first.write({"period": "2q"})

    def test_after_the_deadline(self):
        correction = self._correct()
        self.assertFalse(self.filed.can_correct, "It is being corrected")
        with freeze_time("2026-04-26"):
            correction.invalidate_recordset()
            self.assertIn("until its deadline", correction.blocking)
            correction.unlink()
            with self.assertRaisesRegex(UserError, "next return"):
                self.filed.action_correct()

    def test_what_comes_late_is_on_the_next_return(self):
        """An invoice of February that arrives in April"""
        late = self._book("in_invoice", [(100, "VAT-IN-V81-21")])
        self.assertEqual(late.date.month, 4)
        self.assertEqual(
            self._amounts(self._make("2q")), {"81": 100, "59": 21, "72": 21}
        )

    def test_negative_amount_of_the_corrected_return(self):
        """The next return takes what the last version of this one left"""
        correction = self._correct()
        self._book("in_refund", [(3000, "VAT-IN-V81-21")])
        correction.action_update()
        correction._close()
        following = self._make("2q")
        line = following.line_ids.filtered(lambda ln: ln.grid == "81")
        self.assertAlmostEqual(line.amount_before, 1400.55 - 3000)
