# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""The schedule against another way to get there: walk over the period day by day."""

import calendar
import random
from datetime import date, timedelta

from odoo.tests import BaseCase, tagged

from ..schedule import spread


def by_day(amount, method, start, end, booked):
    """{month: amount}, unrounded"""
    days = [start + timedelta(days=n) for n in range((end - start).days + 1)]
    if method == "day":
        weights = [(day, 1) for day in days]
    elif method == "month":
        weights = [(d, 1 / calendar.monthrange(d.year, d.month)[1]) for d in days]
    else:
        # a started month is a month, but the last one only when it is whole
        months = sorted({(d.year, d.month) for d in days})
        if len(months) > 1 and (end + timedelta(days=1)).day != 1:
            months.pop()
        weights = [(date(y, m, 1), 1) for y, m in months]
    total = sum(weight for _day, weight in weights)
    out = {}
    first = (booked.year, booked.month)
    for day, weight in weights:
        month = max((day.year, day.month), first)
        out[month] = out.get(month, 0) + amount * weight / total
    return out


@tagged("post_install", "-at_install")
class TestSchedule(BaseCase):
    def check(self, amount, method, start, end, booked):
        rows = spread(amount, method, start, end, booked, lambda x: round(x, 2))
        got = {(day.year, day.month): value for day, value in rows}
        name = (amount, method, start, end, booked)
        self.assertEqual(len(got), len(rows), name)
        self.assertAlmostEqual(sum(got.values()), amount, 6, name)
        expected = by_day(amount, method, start, end, booked)
        so_far = right = 0.0
        for month in sorted(set(got) | set(expected)):
            so_far += got.get(month, 0)
            right += expected.get(month, 0)
            self.assertLessEqual(abs(so_far - right), 0.00501, (name, month))

    def test_random(self):
        rng = random.Random(19)
        for _n in range(600):
            start = date(2023, 1, 1) + timedelta(days=rng.randrange(900))
            end = start + timedelta(days=rng.choice([0, 13, 30, 89, 364, 365, 800]))
            booked = start + timedelta(days=rng.randrange(-70, 200))
            amount = round(rng.uniform(-9999, 9999), 2)
            for method in ("day", "month", "full_month"):
                self.check(amount, method, start, end, booked)

    def test_as_the_documentation_says(self):
        """1200 for a year: the amounts Odoo's public documentation gives"""

        def rows(method, start, end):
            return [
                value
                for _day, value in spread(
                    1200.0, method, start, end, start, lambda x: round(x, 2)
                )
            ]

        year = date(2023, 1, 1), date(2023, 12, 31)
        self.assertEqual(rows("day", *year)[:2], [101.92, 92.05])
        self.assertEqual(rows("month", *year), [100.0] * 12)
        self.assertEqual(rows("full_month", *year), [100.0] * 12)
        middle = date(2023, 4, 16), date(2024, 4, 15)
        self.assertEqual(rows("month", *middle), [50.0, *[100.0] * 11, 50.0])
        self.assertEqual(rows("full_month", *middle), [100.0] * 12 + [0.0])
