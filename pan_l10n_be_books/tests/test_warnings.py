# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""What the return says before somebody closes it."""

from datetime import date

from freezegun import freeze_time

from odoo.exceptions import UserError
from odoo.tests import tagged

from ..models import intervat_rules
from .common import FEBRUARY, SALE, BelgianBooksCommon


@tagged("post_install", "-at_install")
class TestWarnings(BelgianBooksCommon):
    def _entry(self, *lines, day=FEBRUARY):
        """lines: (account, debit less credit, grid or False)"""
        tags = self.env["account.account.tag"].search([("country_id.code", "=", "BE")])
        move = self.env["account.move"].create(
            {
                "date": day,
                "journal_id": self.company_data["default_journal_misc"].id,
                "line_ids": [
                    (
                        0,
                        0,
                        {
                            "account_id": account.id,
                            "balance": balance,
                            "tax_tag_ids": [
                                (6, 0, tags.filtered(lambda t, g=grid: t.name == g).ids)
                            ],
                        },
                    )
                    for account, balance, grid in lines
                ],
            }
        )
        move.action_post()
        return move

    def test_clean(self):
        self._quarter()
        vat_return = self._make()
        self.assertFalse(vat_return.blocking)
        self.assertFalse(vat_return.warnings)

    def test_vat_without_its_grid(self):
        """Somebody took the grid off the VAT line: the accounts and the grids differ"""
        self._quarter()
        invoice = self._book("out_invoice", [(1000, SALE[21])])
        invoice.line_ids.filtered("tax_line_id").tax_tag_ids = False
        vat_return = self._make()
        self.assertIn("differ by", vat_return.blocking)
        self.assertIn(invoice.name, vat_return.blocking)
        with self.assertRaises(UserError):
            vat_return._close()

    def test_negative_amount(self):
        revenue = self.company_data["default_account_revenue"]
        self._entry((revenue, 100, "03"), (revenue, -100, False))
        self.assertIn("cannot be negative: 03", self._make().blocking)

    def test_period_not_over(self):
        self.assertIn("not over", self._make(year=2099).blocking)

    def test_no_vat_number(self):
        self.company.vat = False
        self.assertIn("no valid Belgian VAT number", self._make().blocking)

    def test_vat_account_without_a_grid(self):
        account = self._tax("VAT-IN-V81-21").invoice_repartition_line_ids.account_id
        revenue = self.company_data["default_account_revenue"]
        entry = self._entry((account, 50, False), (revenue, -50, False))
        self.assertIn(entry.name, self._make().warnings)

    def test_customer_without_a_foreign_number(self):
        self._book("out_invoice", [(100, "VAT-OUT-00-EU-L")])
        self._book("out_invoice", [(70, "VAT-OUT-00-EU-S")], partner=self.customer_de)
        vat_return = self._make()
        self.assertIn(self.customer.name, vat_return.warnings)
        self.assertNotIn(self.customer_de.name, vat_return.warnings)

    def test_listing_equals_the_return(self):
        for move_type, amount, key in (
            ("out_invoice", 500, "VAT-OUT-00-EU-L"),
            ("out_invoice", 70.55, "VAT-OUT-00-EU-S"),
            ("out_invoice", 30, "VAT-OUT-00-EU-T"),
            ("out_refund", 100, "VAT-OUT-00-EU-L"),
        ):
            self._book(move_type, [(amount, key)], partner=self.customer_de)
        vat_return = self._make()
        self.assertFalse(vat_return.warnings)
        action = vat_return.action_open_listing()
        listing = self.env[action["res_model"]].browse(action["res_id"])
        self.assertEqual(listing.amount_total, 500.55)
        self.assertEqual(vat_return._intra_total(), 500.55)
        self.assertEqual(sorted(listing.client_ids.mapped("code")), ["L", "S", "T"])

    def test_draft_of_the_period(self):
        self._book("out_invoice", [(100, SALE[21])], post=False)
        self.assertRegex(self._make().warnings, "Bakkerij Peeters 02/10/2026 .*121.00")

    def test_earlier_entries(self):
        """Posted after the return of its period, by somebody whom the lock let through"""
        self._make()._close()
        self.company.tax_lock_date = False
        late = self._book("out_invoice", [(100, SALE[21])])
        second = self._make("2q")
        self.assertIn(late.name, second.warnings)
        self.assertFalse(self._amounts(second))
        second.include_earlier = True
        self.assertEqual(self._amounts(second), {"03": 100, "54": 21, "71": 21})
        self.assertFalse(second.warnings)
        second._close()
        self.assertEqual(late.pan_be_vat_return_id, second)

    def test_entered_late_in_a_period_before_the_first_return(self):
        """What was there before was reported elsewhere, what came later was not"""
        before = self._book("out_invoice", [(100, SALE[21])], "2025-11-03")
        first = self._make()
        first._close()
        self.company.tax_lock_date = False
        late = self._book("out_invoice", [(50, SALE[21])], "2025-11-04")
        first.sudo().closed_on = "2026-04-02"
        for invoice, day in ((before, "2026-01-05"), (late, "2026-04-20")):
            invoice.flush_recordset()
            self.env.cr.execute(
                "UPDATE account_move SET create_date = %s WHERE id = %s",
                [day, invoice.id],
            )
        self.env.invalidate_all()
        warnings = self._make("2q").warnings
        self.assertIn(late.name, warnings)
        self.assertNotIn(before.name, warnings)

    def test_first_return_with_older_entries(self):
        self._book("out_invoice", [(100, SALE[21])])
        second = self._make("2q")
        self.assertIn("entries from 02/10/2026", second.warnings)
        self.company.tax_lock_date = date(2026, 3, 31)
        second.invalidate_recordset()
        self.assertFalse(second.warnings, "Filed elsewhere")

    def test_listing_proposes_the_period_of_the_return(self):
        Listing = self.env["partner.vat.intra"].with_company(self.company)
        for day, periodicity, expected in (
            ("2026-11-10", "quarter", "332026"),
            ("2026-01-10", "quarter", "342025"),
            ("2026-01-10", "month", "122025"),
        ):
            self.company.pan_be_vat_periodicity = periodicity
            with self.subTest(day=day, per=periodicity), freeze_time(day):
                self.assertEqual(Listing.create({}).period_code, expected)

    def test_change_is_named_once(self):
        """Not again on every later return: somebody would pay it twice"""
        invoice = self._book("out_invoice", [(100, SALE[21])])
        first, second = self._make(), self._make("2q")
        first._close()
        self.company.tax_lock_date = False
        invoice.button_draft()
        second.invalidate_recordset()
        self.assertIn(first.name, second.warnings)
        second._close()
        third = self._make("3q")
        self.assertNotIn("changed after closing", third.warnings)
        first.invalidate_recordset()
        self.assertIn("changed after closing", first.warnings)
        second.action_draft()
        self.assertIn(first.name, second.warnings)
        second._close()
        # And another change is named again
        invoice.invoice_line_ids.price_unit = 300
        self.company.tax_lock_date = False
        invoice.action_post()
        third.invalidate_recordset()
        # 100 less, seen on the second return, and then 300 more
        self.assertIn(first.name + " (03 ", third.warnings)
        self.assertRegex(third.warnings, r"03 .?300[.]00.*54 .?63[.]00")
        # Closed with that one as well: a reset forgets only what it saw
        third._close()
        self.assertEqual([one[0] for one in first.changes_seen], [second.id, third.id])
        third.action_draft()
        self.assertEqual([one[0] for one in first.changes_seen], [second.id])

    def test_negative_grid_names_the_entry(self):
        """A deposit at 6% deducted on an invoice at 12%"""
        invoice = self._book("out_invoice", [(1000, SALE[12]), (-300, SALE[6])])
        blocking = self._make().blocking
        self.assertIn(invoice.name, blocking)
        self.assertIn("credit note", blocking)

    def test_late_eu_sale_is_on_the_listing_of_its_period(self):
        self._make()._close()
        self.company.tax_lock_date = False
        late = self._book(
            "out_invoice", [(500, "VAT-OUT-00-EU-L")], partner=self.customer_de
        )
        second = self._make("2q", include_earlier=True)
        self.assertRegex(second.warnings, f"listing of their own period: {late.name}")
        self.assertNotIn("The intra-Community listing has", second.warnings)

    def test_changed_after_closing(self):
        invoice = self._book("out_invoice", [(100, SALE[21])])
        first = self._make()
        first._close()
        self.company.tax_lock_date = False
        invoice.button_draft()
        first.invalidate_recordset()
        self.assertIn("changed after closing", first.warnings)
        self.assertIn(first.name, self._make("2q").warnings)

    def test_earlier_return_open_or_missing(self):
        first = self._make()
        second = self._make("2q")
        self.assertIn("Close or delete first: 2026/Q1", second.blocking)
        with self.assertRaisesRegex(UserError, "2026/Q1"):
            second._close()
        first._close()
        second.invalidate_recordset()
        self.assertFalse(second.blocking)
        self.assertIn("no return between", self._make("4q").warnings)

    def test_entries_of_an_open_return_are_not_missed(self):
        self._make("4q", year=2025)._close()
        self._book("out_invoice", [(100, SALE[21])])
        self._make()
        second = self._make("2q", include_earlier=True)
        self.assertFalse(self._amounts(second))
        second.include_earlier = False
        self.assertNotIn("Include Earlier", second.warnings)

    def test_changed_while_open(self):
        """One message that says what to do, not one about a difference"""
        vat_return = self._make()
        self._book("out_invoice", [(100, SALE[21])])
        vat_return.invalidate_recordset()
        self.assertEqual(vat_return.blocking, "Entries changed. Press Update.")
        vat_return.action_update()
        self.assertFalse(vat_return.blocking)

    def test_earlier_return_after_a_later_one(self):
        """What it carries over would be lost"""
        self._make("2q")._close()
        self.assertIn("2026/Q2 is closed already", self._make().blocking)

    def test_books_locked(self):
        self._book("out_invoice", [(100, SALE[21])])
        vat_return = self._make()
        self.assertNotIn("The books are locked", vat_return.warnings)
        self.company.fiscalyear_lock_date = date(2026, 3, 31)
        vat_return.invalidate_recordset()
        self.assertIn("The books are locked until", vat_return.warnings)

    def test_rules(self):
        def codes(**amounts):
            amounts = {grid[1:]: amount for grid, amount in amounts.items()}
            return [r.code for r, _left, _right in intervat_rules.broken(amounts)]

        self.assertEqual(codes(g03=1000, g54=210), [])
        self.assertEqual(codes(g03=1000, g54=271.99), [])
        self.assertEqual(codes(g03=1000, g54=272), ["O"])
        self.assertEqual(codes(g03=1000), ["O"])
        self.assertEqual(codes(g86=1000, g55=272), ["P"])
        self.assertEqual(codes(g87=1000, g56=200, g57=100), ["Q"])
        self.assertEqual(codes(g81=1000, g59=272), ["S"])
        self.assertEqual(codes(g63=62), ["T"])
        self.assertEqual(codes(g64=62), ["U"])
        self.assertEqual(codes(g00=500), ["00"])
        self.assertEqual(
            intervat_rules.without_vat({"87": 10, "88": 5, "55": 1}),
            [(("87",), ("56", "57"))],
        )

    def test_rule_on_the_screen(self):
        self._book("in_invoice", [(1000, "VAT-IN-V81-00-EU")], partner=self.vendor_de)
        self.assertIn("grid 86 or 88, but no VAT in grid 55", self._make().warnings)

    def test_vat_numbers(self):
        for number in ("BE0477472701", "be 0477.472.701", "477472701"):
            self.assertEqual(intervat_rules.belgian_number(number), "0477472701")
        for number in (False, "", "BE0477472702", "NL123456789B01", "BE04774727"):
            self.assertFalse(intervat_rules.belgian_number(number), number)

    def test_closed_returns_that_nobody_touched(self):
        for quarter in "1q", "2q", "3q":
            self._make(quarter)._close()
        self.assertFalse(any(self.Return.search([]).mapped("warnings")))
