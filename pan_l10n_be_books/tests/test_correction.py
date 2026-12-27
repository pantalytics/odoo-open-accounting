# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""A filed return is replaced until its deadline; after that the next return has it."""

from datetime import date

from freezegun import freeze_time

from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import SALE, BelgianBooksCommon


@tagged("post_install", "-at_install")
@freeze_time("2026-04-10")
class TestCorrection(BelgianBooksCommon):
    def setUp(self):
        super().setUp()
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
        self.assertEqual(codes["4112"], 21)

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

    def test_one_at_a_time(self):
        first = self._correct()
        self.assertEqual(self._correct(), first)
        with self.assertRaises(UserError):
            first.write({"period": "2q"})

    def test_after_the_deadline(self):
        correction = self._correct()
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
