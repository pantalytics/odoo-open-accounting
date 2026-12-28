# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from random import Random

from odoo.tests import BaseCase, tagged

from ..schedule import amortize, due_dates


def cents(value):
    return round(value + 1e-9, 2)


@tagged("post_install", "-at_install")
class TestLoanSchedule(BaseCase):
    def test_known_payments(self):
        """Figures from any annuity table"""
        for amount, rate, count, payment in (
            (100000, 5, 360, 536.82),
            (200000, 4, 240, 1211.96),
            (12000, 6, 12, 1032.80),
        ):
            rows = amortize(amount, rate, "annuity", 1, count, cents)
            for principal, interest in rows[:-1]:
                self.assertAlmostEqual(principal + interest, payment, 2)
            self.assertAlmostEqual(sum(rows[-1]), payment, delta=count * 0.01)

    def test_linear_and_bullet(self):
        rows = amortize(12000, 6, "linear", 3, 4, cents)
        self.assertEqual(rows, [(3000, 180), (3000, 135), (3000, 90), (3000, 45)])
        rows = amortize(12000, 6, "bullet", 12, 3, cents)
        self.assertEqual(rows, [(0, 720), (0, 720), (12000, 720)])
        rows = amortize(1000, 0, "annuity", 1, 3, cents)
        self.assertEqual(rows, [(333.33, 0), (333.33, 0), (333.34, 0)])

    def test_against_decimals(self):
        """Every schedule pays back the loan to the cent, with the interest of what is
        owed, worked out here in decimals."""
        random = Random(20261226)
        cent = Decimal("0.01")
        for _case in range(400):
            amount = Decimal(random.randint(10000, 90000000)) / 100
            rate = Decimal(random.randint(0, 1500)) / 100
            months = random.choice((1, 3, 6, 12))
            count = random.randint(1, 120)
            method = random.choice(("annuity", "linear", "bullet"))
            rows = amortize(float(amount), float(rate), method, months, count, cents)
            owed = amount
            for principal, interest in rows:
                exact = owed * rate / 100 * months / 12
                self.assertLessEqual(
                    abs(Decimal(repr(interest)) - exact), cent / 2 + Decimal("1e-6")
                )
                self.assertGreaterEqual(principal, 0)
                owed -= Decimal(repr(principal)).quantize(cent, ROUND_HALF_UP)
            self.assertEqual(owed, 0, (amount, rate, months, count, method))

    def test_dates(self):
        self.assertEqual(
            due_dates(date(2027, 12, 31), 1, 4),
            [
                date(2027, 12, 31),
                date(2028, 1, 31),
                date(2028, 2, 29),
                date(2028, 3, 31),
            ],
        )
        self.assertEqual(
            due_dates(date(2027, 2, 28), 1, 3, end_of_month=True),
            [date(2027, 2, 28), date(2027, 3, 31), date(2027, 4, 30)],
        )
