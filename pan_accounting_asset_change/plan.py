# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""What an asset depreciates, and when. No Odoo in here.

A row is what is booked on one day, for the days `start` to `stop`. In between the rows
are parts: (from, to, amount), on a clock that counts in months or in days, in which an
amount is spread evenly. Parts can be cut, moved and booked per period again."""

import calendar
from datetime import date, timedelta
from fractions import Fraction
from typing import NamedTuple

DAY = timedelta(days=1)


class Row(NamedTuple):
    start: date
    stop: date
    day: date
    amount: float

    def dump(self):
        return [*(day.isoformat() for day in self[:3]), self.amount]

    @classmethod
    def load(cls, values):
        return cls(*(date.fromisoformat(day) for day in values[:3]), values[3])


def exact(amount):
    """13.1 is meant, not the nearest number a computer has"""
    return Fraction(repr(float(amount)))


def _length(month):
    return calendar.monthrange(month // 12, month % 12 + 1)[1]


class Clock:
    """The time at the start of a day. Per month every month is as long as any other, and
    a day is a part of its month. Else every day is as long as any other."""

    def __init__(self, per_day=False):
        self.per_day = per_day

    def at(self, day):
        if self.per_day:
            return Fraction(day.toordinal())
        month = day.year * 12 + day.month - 1
        return month + Fraction(day.day - 1, _length(month))

    def day(self, time):
        """The day that starts nearest to this time"""
        if self.per_day:
            return date.fromordinal(round(time))
        month = int(time)
        days = round((time - month) * _length(month))
        return date(month // 12, month % 12 + 1, 1) + days * DAY

    def mover(self, start, resume):
        """What a time is after a pause. From the 10th to the 10th is a number of whole
        months, though the rest of one month has more days than that of the other."""
        begin, again = self.at(start), self.at(resume)
        ends = [(day + DAY).day == 1 for day in (start, resume)]
        if self.per_day or not (start.day == resume.day or all(ends)):
            return None, lambda time: time + again - begin
        turn = Fraction(int(begin) + 1)
        scale = (int(again) + 1 - again) / (turn - begin)
        return (
            turn,
            lambda time: (
                again + (time - begin) * scale
                if time <= turn
                else time + int(again) - int(begin)
            ),
        )


def done(parts, time):
    """What is depreciated of these parts by that time"""
    total = Fraction(0)
    for begin, end, amount in parts:
        if time >= end:
            total += amount
        elif time > begin:
            total += amount * (time - begin) / (end - begin)
    return total


def split(rows, day, clock, rounding, booked_on=None):
    """The rows until the day before `day`, and the parts from that day on"""
    before, parts = [], []
    for row in rows:
        whole = exact(row.amount)
        begin, end = clock.at(row.start), clock.at(row.stop + DAY)
        if row.stop < day:
            before.append(row)
        elif row.start >= day:
            parts.append((begin, end, whole))
        else:
            now = clock.at(day)
            amount = rounding(float(done([(begin, end, whole)], now)))
            last = day - DAY
            before.append(Row(row.start, last, booked_on or last, amount))
            parts.append((now, end, whole - exact(amount)))
    return before, parts


def move(parts, start, resume, clock):
    """The parts, later by the time between the two days"""
    turn, later = clock.mover(start, resume)
    moved = []
    for begin, end, amount in parts:
        if turn and begin < turn < end:
            first = done([(begin, end, amount)], turn)
            moved.append((later(begin), later(turn), first))
            moved.append((later(turn), later(end), amount - first))
        else:
            moved.append((later(begin), later(end), amount))
    return moved


def fresh(method, factor, value, salvage, start, stop, clock, year_end):
    """The parts for a value that is left on `start`, until `stop`. `year_end` gives the
    last day of the fiscal year a day is in."""
    value, salvage = exact(value), exact(salvage)
    rest, limit = value - salvage, salvage if method.endswith("-limit") else 0
    if not rest:
        return []
    begin, end = clock.at(start), clock.at(stop + DAY)
    if method == "linear-limit" and not clock.per_day:
        # As much a year as without a salvage value, so it is there sooner
        end = begin + (end - begin) * rest / value
    if clock.per_day or method.startswith("linear"):
        return [(begin, end, rest)]
    per_month = rest / (end - begin)
    parts, day = [], start
    while rest and day <= stop:
        last = year_end(day)
        time = min(clock.at(last + DAY), end)
        months = time - begin
        a_month = (rest + limit) * exact(factor) / 12
        if method == "degr-linear":
            a_month = max(a_month, per_month, key=abs)
        amount = min(a_month * months, rest, key=abs)
        if last >= stop:
            amount = rest
        parts.append((begin, time, amount))
        rest -= amount
        begin, day = time, last + DAY
    return parts


def book(parts, clock, period_end, rounding):
    """A row for each period. The sum of the rows is right to the cent on every day."""
    if not parts:
        return []
    rows, before = [], 0.0
    total = rounding(float(sum(part[2] for part in parts)))
    day = clock.day(parts[0][0])
    stop = max(clock.day(parts[-1][1]) - DAY, day)
    while day <= stop:
        end = period_end(day)
        last = min(end, stop)
        so_far = rounding(float(done(parts, clock.at(last + DAY))))
        if last == stop:
            so_far = total
        if amount := rounding(so_far - before):
            booked = last if clock.per_day else end
            rows.append(Row(day, last, booked, amount))
        before, day = so_far, end + DAY
    return rows
