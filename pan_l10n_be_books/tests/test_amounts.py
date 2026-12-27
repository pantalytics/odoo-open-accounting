# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""Every amount against a calculation that knows nothing of Odoo (ledger.py)."""

from datetime import date
from decimal import Decimal

from odoo import Command
from odoo.tests import tagged

from .common import SALE, BelgianBooksCommon
from .ledger import Ledger, cent


@tagged("post_install", "-at_install")
class TestAmounts(BelgianBooksCommon):
    def _check(self, ledger, **kwargs):
        self._assert_ledger(self._make(**kwargs), ledger)

    def test_sales_at_every_rate(self):
        ledger = Ledger()
        for rate, amount in ((21, 1234.56), (12, 99.99), (6, 0.35)):
            self._book("out_invoice", [(amount, SALE[rate])])
            ledger.sale(amount, rate)
        self._book("out_invoice", [(75, "VAT-OUT-00-L")])
        ledger.other_sale("00", 75)
        self._check(ledger)

    def test_sales_credit_notes(self):
        ledger = Ledger()
        for rate in (21, 12, 6):
            self._book("out_invoice", [(1000, SALE[rate])])
            self._book("out_refund", [(150.45, SALE[rate])])
            ledger.sale(1000, rate)
            ledger.sale_credit(150.45, rate)
        self._check(ledger)

    def test_sales_without_belgian_vat(self):
        ledger = Ledger()
        for key, grid, credit in (
            ("VAT-OUT-00-CC", "45", "49"),
            ("VAT-OUT-00-EU-S", "44", "48"),
            ("VAT-OUT-00-EU-L", "46", "48"),
            ("VAT-OUT-00-EU-T", "46", "48"),
            ("VAT-OUT-00-ROW", "47", "49"),
        ):
            self._book("out_invoice", [(810.5, key)], partner=self.customer_de)
            self._book("out_refund", [(10.25, key)], partner=self.customer_de)
            ledger.other_sale(grid, 810.5)
            ledger.other_sale(credit, 10.25)
        self._check(ledger)

    def test_purchases_and_credit_notes(self):
        ledger = Ledger()
        for grid in ("81", "82", "83"):
            suffix = "-G" if grid == "82" else ""
            for rate in (21, 12, 6):
                key = f"VAT-IN-V{grid}-{rate:02d}{suffix}"
                self._book("in_invoice", [(611.17, key)])
                self._book("in_refund", [(11.11, key)])
                ledger.purchase(grid, 611.17, rate)
                ledger.purchase_credit(grid, 11.11, rate)
        self._check(ledger)

    def test_reverse_charge_eu_and_import(self):
        ledger = Ledger()
        for kind, key in (
            ("eu_goods", "VAT-IN-V{}-21-EU{}"),
            ("co_contractor", "VAT-IN-V{}-21-CC"),
            ("import", "VAT-IN-V{}-21-ROW-CC"),
        ):
            for grid in ("81", "82", "83"):
                tax = key.format(grid, "-G" if grid == "82" else "")
                self._book("in_invoice", [(1500.33, tax)], partner=self.vendor_de)
                self._book("in_refund", [(500.10, tax)], partner=self.vendor_de)
                ledger.reverse(kind, grid, 1500.33, 21)
                ledger.reverse_credit(kind, grid, 500.10)
        for rate in (21, 12, 6):
            tax = f"VAT-IN-V82-{rate:02d}-EU-S"
            self._book("in_invoice", [(250, tax)], partner=self.vendor_de)
            ledger.reverse("eu_services", "82", 250, rate)
        self._check(ledger)

    def test_vat_that_is_not_deductible(self):
        """It is part of the price: it goes with the base, not in 59"""
        ledger = Ledger()
        for key, grid, rate, deductible in (
            ("VAT-IN-V82-CAR-EXC", "82", 21, 50),
            ("VAT-IN-V82-D35", "82", 21, 35),
            ("VAT-IN-V83-21-D35", "83", 21, 35),
            ("VAT-IN-V82-D85", "82", 21, 85),
            ("VAT-IN-V81-21-ND", "81", 21, 0),
            ("VAT-IN-V82-12-S-ND", "82", 12, 0),
            ("VAT-IN-V83-06-IG-ND", "83", 6, 0),
        ):
            self._book("in_invoice", [(1000, key)])
            self._book("in_refund", [(200, key)])
            ledger.purchase(grid, 1000, rate, deductible)
            ledger.purchase_credit(grid, 200, rate, deductible)
        self._book(
            "in_invoice", [(1000, "VAT-IN-V82-21-EU-G-D50")], partner=self.vendor_de
        )
        ledger.reverse("eu_goods", "82", 1000, 21, 50)
        self._check(ledger)

    def test_credit_note_on_eu_purchase_half_deductible(self):
        """210 was due and 105 deducted. The credit note gives back the 105 that the
        company paid."""
        self._book(
            "in_invoice", [(1000, "VAT-IN-V82-21-EU-G-D50")], partner=self.vendor_de
        )
        self._book(
            "in_refund", [(1000, "VAT-IN-V82-21-EU-G-D50")], partner=self.vendor_de
        )
        self.assertFalse(self._make().balance)

    def test_foreign_currency(self):
        """In euros at the rate of the day. Two dollars for a euro, then four."""
        usd = self.env.ref("base.USD")
        usd.active = True
        usd.rate_ids.unlink()
        usd.rate_ids = [
            Command.create({"name": day, "rate": rate, "company_id": self.company.id})
            for day, rate in ((date(2026, 1, 1), 2), (date(2026, 3, 1), 4))
        ]
        self._book("out_invoice", [(1000, SALE[21])], currency=usd)
        self._book("out_invoice", [(1000, SALE[21])], date(2026, 3, 5), currency=usd)
        self._book("in_refund", [(100, "VAT-IN-V81-21")], currency=usd)
        self._book("in_invoice", [(400, "VAT-IN-V81-21")], currency=usd)
        ledger = Ledger()
        ledger.sale(500, 21)
        ledger.sale(250, 21)
        ledger.purchase("81", 200, 21)
        ledger.purchase_credit("81", 50, 21)
        self._check(ledger)

    def test_rounding(self):
        """VAT is rounded per invoice, never on the total of the grid"""
        ledger, base = Ledger(), Decimal("0")
        for amount in (0.07, 0.12, 10.02, 33.33, 1.19, 7.77, 0.02):
            for _twice in range(2):
                self._book("out_invoice", [(amount, SALE[21])])
                ledger.sale(amount, 21)
                base += Decimal(str(amount))
        self.assertNotEqual(ledger.grids["54"], cent(base * 21 / 100))
        self._check(ledger)

    def test_rounding_of_lines_on_one_invoice(self):
        """Three lines of 0.33: 21% of 0.99, not three times 21% of 0.33"""
        self.company.tax_calculation_rounding_method = "round_globally"
        self._book("out_invoice", [(0.38, SALE[21])] * 3)
        amounts = self._amounts(self._make())
        self.assertEqual(amounts, {"03": 1.14, "54": 0.24, "71": 0.24})

    def test_month_and_quarter(self):
        """Three months are the quarter"""
        ledgers = {}
        days = {1: date(2026, 1, 31), 2: date(2026, 2, 1), 3: date(2026, 3, 31)}
        for month, day in days.items():
            ledgers[month] = self._quarter(day)
            self._book("out_invoice", [(month * 10, SALE[21])], day)
            ledgers[month].sale(month * 10, 21)
        self._book("out_invoice", [(9999, SALE[21])], date(2025, 12, 31))
        self._book("out_invoice", [(9999, SALE[21])], date(2026, 4, 1))
        total = Ledger()
        for month, ledger in ledgers.items():
            monthly = self._make(f"{month}m")
            self._assert_ledger(monthly, ledger)
            for grid, amount in ledger.grids.items():
                total.grids[grid] += amount
            monthly.unlink()
        self._check(total)

    def test_draft_and_cancelled_are_not_on_it(self):
        self._book("out_invoice", [(500, SALE[21])], post=False)
        self._book("out_invoice", [(600, SALE[21])]).button_draft()
        cancelled = self._book("out_invoice", [(700, SALE[21])])
        cancelled.button_draft()
        cancelled.button_cancel()
        self.assertFalse(self._amounts(self._make()))

    def test_negative_amount_goes_to_the_next_return(self):
        """Credit notes above the purchases: nothing on this return, the rest is taken
        off the next one. Without the VAT, which has a grid of its own."""
        self._book("in_invoice", [(100, "VAT-IN-V81-21")])
        self._book("in_refund", [(400, "VAT-IN-V81-21")])
        self._book("in_invoice", [(1000, "VAT-IN-V81-21")], date(2026, 5, 5))
        first = self._make()
        self.assertEqual(
            self._amounts(first), {"85": 400, "59": 21, "63": 84, "71": 63}
        )
        first._close()
        second = self._make("2q")
        self.assertEqual(self._amounts(second), {"81": 700, "59": 210, "72": 210})
        line = second.line_ids.filtered(lambda ln: ln.grid == "81")
        self.assertEqual((line.amount_books, line.amount_before), (1000, -300))

    def test_cash_basis(self):
        """VAT on payment: on the return of the payment"""
        self.company.tax_exigibility = True
        tax = self._tax(SALE[21]).copy({"name": "21% on payment"})
        transition = self.env["account.account"].create(
            {
                "name": "VAT not due yet",
                "code": "451999",
                "account_type": "liability_current",
                "reconcile": True,
            }
        )
        tax.write(
            {
                "tax_exigibility": "on_payment",
                "cash_basis_transition_account_id": transition.id,
            }
        )
        invoice = self._book("out_invoice", [(1000, SALE[21])], post=False)
        invoice.invoice_line_ids.tax_ids = tax
        invoice.action_post()
        first = self._make()
        self.assertFalse(self._amounts(first))
        first._close()
        self._register_payment(invoice, payment_date=date(2026, 5, 4), amount=605)
        self.assertFalse(self._make("2q").blocking)
        self.assertEqual(
            self._amounts(self.Return.search([("period", "=", "2q")])),
            {"03": 500, "54": 105, "71": 105},
        )
