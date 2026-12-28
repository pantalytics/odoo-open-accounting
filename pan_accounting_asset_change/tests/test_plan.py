# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""The plan against another way to get there: walk over it day by day."""

import calendar
import random
from datetime import date, timedelta
from decimal import Decimal
from fractions import Fraction

from odoo.tests import BaseCase, tagged

from ..plan import Clock, Row, book, done, exact, fresh, move, split

DAY = timedelta(days=1)


def cents(amount):
    return round(amount, 2)


def month_end(day):
    return day.replace(day=calendar.monthrange(day.year, day.month)[1])


def weight(day, per_day):
    """What a day counts for"""
    if per_day:
        return Fraction(1)
    return Fraction(1, calendar.monthrange(day.year, day.month)[1])


@tagged("post_install", "-at_install")
class TestPlan(BaseCase):
    def walk(self, value, start, stop, per_day):
        """{last day of the month: what is depreciated by then, unrounded}"""
        days = [start + timedelta(days=n) for n in range((stop - start).days + 1)]
        total = sum(weight(day, per_day) for day in days)
        out, so_far = {}, Fraction(0)
        for day in days:
            so_far += weight(day, per_day)
            out[month_end(day)] = Fraction(str(value)) * so_far / total
        return out

    def check(self, rows, value, start, stop, per_day, name):
        expected = self.walk(value, start, stop, per_day)
        self.assertEqual(
            sum(Decimal(str(row.amount)) for row in rows), Decimal(str(value)), name
        )
        self.assertEqual((rows[0].start, rows[-1].stop), (start, stop), name)
        so_far = Decimal(0)
        for row in rows:
            so_far += Decimal(str(row.amount))
            right = expected[month_end(row.day)]
            self.assertLessEqual(
                abs(Fraction(so_far) - right), Fraction(50001, 10**7), name
            )

    def test_a_new_life(self):
        rng = random.Random(19)
        for _n in range(400):
            start = date(2023, 1, 1) + timedelta(days=rng.randrange(900))
            stop = start + timedelta(days=rng.choice((20, 45, 89, 365, 800, 2000)))
            value = round(rng.uniform(500, 90000) * rng.choice((1, -1)), 2)
            per_day = rng.random() < 0.5
            clock = Clock(per_day)
            parts = fresh("linear", 0, value, 0.0, start, stop, clock, None)
            rows = book(parts, clock, month_end, cents)
            name = (value, start, stop, per_day)
            self.check(rows, value, start, stop, per_day, name)

    def test_a_pause(self):
        """Per day: the same amount a day, as many days later. Per month: the same a month,
        and nothing in the days in between."""
        rng = random.Random(7)
        for _n in range(400):
            start = date(2023, 1, 1) + timedelta(days=rng.randrange(900))
            stop = start + timedelta(days=rng.choice((60, 365, 800, 2000)))
            life = (stop - start).days
            pause = start + timedelta(days=rng.randrange(1, life))
            resume = pause + timedelta(days=rng.choice((1, 9, 31, 90, 365, 500)))
            value = round(rng.uniform(5000, 90000), 2)
            per_day = rng.random() < 0.5
            clock = Clock(per_day)
            name = (value, start, stop, pause, resume, per_day)
            rows = book(
                fresh("linear", 0, value, 0.0, start, stop, clock, None),
                clock,
                month_end,
                cents,
            )
            before, parts = split(rows, pause, clock, cents)
            after = book(move(parts, pause, resume, clock), clock, month_end, cents)
            total = sum(Decimal(str(row.amount)) for row in before + after)
            self.assertEqual(total, Decimal(str(value)), name)
            self.assertLess(max(row.day for row in before), pause, name)
            self.assertEqual(after[0].start, resume, name)
            gone = self.walk(value, start, pause - DAY, per_day)
            all_days = [start + timedelta(days=n) for n in range(life + 1)]
            weights = sum(weight(day, per_day) for day in all_days)
            a_unit = Fraction(str(value)) / weights
            until = sum(weight(d, per_day) for d in all_days if d < pause)
            self.assertAlmostEqual(
                sum(row.amount for row in before), float(a_unit * until), 1, name
            )
            self.assertTrue(gone)
            if per_day:
                self.assertEqual(after[-1].stop - stop, resume - pause, name)
            for row in after[1:-1]:
                unit = (row.stop - row.start).days + 1 if per_day else 1
                self.assertAlmostEqual(
                    row.amount, float(a_unit * unit), delta=0.05, msg=name
                )

    def test_whole_months_later(self):
        """The same amounts, on other days"""
        clock = Clock()
        amounts = [27.77, 27.78, 27.78] * 12
        day, rows = date(2025, 1, 1), []
        for amount in amounts:
            rows.append(Row(day, month_end(day), month_end(day), amount))
            day = month_end(day) + DAY
        for pause, resume in (
            (date(2025, 4, 1), date(2025, 6, 1)),
            (date(2025, 3, 10), date(2025, 6, 10)),
            (date(2025, 1, 31), date(2026, 2, 28)),
        ):
            before, parts = split(rows, pause, clock, cents)
            after = book(move(parts, pause, resume, clock), clock, month_end, cents)
            got = [row.amount for row in before + after]
            n = len(before)
            if pause.day == 1:
                self.assertEqual(got, amounts)
            else:
                self.assertEqual(cents(got[n - 1] + got[n]), amounts[n - 1])
                self.assertEqual(
                    [*got[: n - 1], *got[n + 1 :]], [*amounts[: n - 1], *amounts[n:]]
                )

    def test_days_there_and_back(self):
        for per_day in (True, False):
            clock = Clock(per_day)
            for n in range(1500):
                day = date(2023, 1, 1) + timedelta(days=n)
                self.assertEqual(clock.day(clock.at(day)), day)

    def test_methods_with_a_salvage_value(self):
        """By the year, as in a textbook"""
        clock = Clock()

        def year_end(day):
            return date(day.year, 12, 31)

        def years(method, factor, value, salvage, start, stop):
            parts = fresh(method, factor, value, salvage, start, stop, clock, year_end)
            return [row.amount for row in book(parts, clock, year_end, cents)]

        five = date(2025, 1, 1), date(2029, 12, 31)
        self.assertEqual(
            years("degressive", 0.4, 1000.0, 0.0, *five),
            [400.0, 240.0, 144.0, 86.4, 129.6],
        )
        self.assertEqual(
            years("degressive", 0.4, 1100.0, 100.0, *five),
            [400.0, 240.0, 144.0, 86.4, 129.6],
        )
        self.assertEqual(
            years("degr-linear", 0.4, 1000.0, 0.0, *five),
            [400.0, 240.0, 200.0, 160.0],
        )
        self.assertEqual(
            years("degr-limit", 0.4, 1000.0, 200.0, *five), [400.0, 240.0, 144.0, 16.0]
        )
        self.assertEqual(
            years("linear-limit", 0.0, 1000.0, 500.0, *five), [200.0, 200.0, 100.0]
        )
        half = date(2025, 7, 1), date(2027, 12, 31)
        self.assertEqual(
            years("degressive", 0.4, 1000.0, 0.0, *half), [200.0, 320.0, 480.0]
        )

    def test_done(self):
        clock = Clock()
        row = Row(date(2025, 4, 1), date(2025, 4, 30), date(2025, 4, 30), 13.1)
        part = (clock.at(row.start), clock.at(row.stop + DAY), exact(row.amount))
        self.assertEqual(done([part], clock.at(date(2025, 4, 16))), Fraction(131, 20))
