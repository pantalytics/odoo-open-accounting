# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""How much of a period is over on a day. No Odoo in here."""

import calendar
from datetime import timedelta
from fractions import Fraction


def month_end(day):
    return day.replace(day=calendar.monthrange(day.year, day.month)[1])


def month_ends(first, last):
    """The last day of every month from that of `first` to that of `last`"""
    day, stop = month_end(first), month_end(last)
    while day <= stop:
        yield day
        day = month_end(day + timedelta(days=1))


def _months(start, end):
    """Months, a part of a month by its days"""
    return sum(
        Fraction(
            (min(day, end) - max(day.replace(day=1), start)).days + 1,
            day.day,
        )
        for day in month_ends(start, end)
    )


def _full_months(start, end):
    """A month that has started is a month. The last one only when it is whole."""
    count = (end.year - start.year) * 12 + end.month - start.month
    return max(count + (end == month_end(end)), 1)


def share(method, start, end, day):
    """The part of start to end, both included, that is over at the end of `day`"""
    if day < start:
        return Fraction(0)
    if day >= end:
        return Fraction(1)
    if method == "day":
        return Fraction((day - start).days + 1, (end - start).days + 1)
    if method == "month":
        return _months(start, day) / _months(start, end)
    count = (day.year - start.year) * 12 + day.month - start.month + 1
    return min(Fraction(count, _full_months(start, end)), Fraction(1))


def spread(amount, method, start, end, booked, rounding):
    """[(last day of the month, amount)], from the month the invoice is booked in. What
    belongs to the months before that is in the first. `rounding` rounds an amount."""
    rows, before = [], 0.0
    if booked > end:
        return [(month_end(booked), amount)]
    for day in month_ends(max(start, booked), end):
        so_far = rounding(amount * float(share(method, start, end, day)))
        rows.append((day, rounding(so_far - before)))
        before = so_far
    return rows
