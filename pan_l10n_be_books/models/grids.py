# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""The grids of the Belgian periodic VAT return and the plain rules on them.

The tax grids and their signs are those of Community's own Belgian tax report
(``l10n_be/data/account_tax_report_data.xml``, LGPL); a test keeps the two equal. The
rules rest on the sources in ``docs/BELGIUM.md``.
"""

import calendar
from collections import namedtuple
from datetime import date, timedelta

from dateutil.easter import easter

from odoo.tools import LazyTranslate, float_round

_lt = LazyTranslate(__name__)

# number: as in the Intervat file; tags: names of the tax grids in Odoo; sign: of the
# balance of a journal item; carry: a negative amount goes to the next return.
Grid = namedtuple("Grid", "code name tags sign carry")


def _grid(code, name, sign, tags=None, carry=False):
    return Grid(code, name, tags or (code,), sign, carry)


FRAMES = [
    (
        _lt("II. Outgoing operations"),
        [
            _grid("00", _lt("Operations subject to a special regulation"), -1),
            _grid("01", _lt("VAT due by the declarant, at the rate of 6%"), -1),
            _grid("02", _lt("VAT due by the declarant, at the rate of 12%"), -1),
            _grid("03", _lt("VAT due by the declarant, at the rate of 21%"), -1),
            _grid(
                "44",
                _lt("Services for which foreign VAT is due by the co-contractor"),
                -1,
            ),
            _grid(
                "45", _lt("Operations for which VAT is due by the co-contractor"), -1
            ),
            _grid(
                "46",
                _lt(
                    "Exempt intra-Community supplies carried out in Belgium and ABC sales"
                ),
                -1,
                ("46L", "46T"),
            ),
            _grid(
                "47",
                _lt("Other exempt operations and operations carried out abroad"),
                -1,
            ),
            _grid(
                "48",
                _lt("Credit notes issued, relating to grids 44 and 46"),
                1,
                ("48s44", "48s46L", "48s46T"),
            ),
            _grid(
                "49",
                _lt(
                    "Credit notes issued, relating to the other operations of frame II"
                ),
                1,
            ),
        ],
    ),
    (
        _lt("III. Incoming operations"),
        [
            _grid(
                "81", _lt("Trade goods, raw materials and consumables"), 1, None, True
            ),
            _grid("82", _lt("Services and miscellaneous goods"), 1, None, True),
            _grid("83", _lt("Investment goods"), 1, None, True),
            _grid("84", _lt("Credit notes received, relating to grids 86 and 88"), -1),
            _grid(
                "85",
                _lt(
                    "Credit notes received, relating to the other operations of frame III"
                ),
                -1,
            ),
            _grid(
                "86",
                _lt(
                    "Intra-Community acquisitions carried out in Belgium and ABC sales"
                ),
                1,
                None,
                True,
            ),
            _grid(
                "87",
                _lt("Other incoming operations for which VAT is due by the declarant"),
                1,
                None,
                True,
            ),
            _grid(
                "88",
                _lt("Intra-Community services with reverse charge"),
                1,
                None,
                True,
            ),
        ],
    ),
    (
        _lt("IV. Tax due"),
        [
            _grid("54", _lt("VAT on the operations in grids 01, 02 and 03"), -1),
            _grid("55", _lt("VAT on the operations in grids 86 and 88"), -1),
            _grid(
                "56",
                _lt(
                    "VAT on the operations in grid 87, except imports with reverse charge"
                ),
                -1,
            ),
            _grid("57", _lt("VAT on imports with reverse charge"), -1),
            _grid("61", _lt("Various VAT regularizations in favour of the State"), -1),
            _grid("63", _lt("VAT to be paid back on credit notes received"), -1),
        ],
    ),
    (
        _lt("V. Deductible tax"),
        [
            _grid("59", _lt("Deductible VAT"), 1),
            _grid(
                "62", _lt("Various VAT regularizations in favour of the declarant"), 1
            ),
            _grid("64", _lt("VAT to be recovered on credit notes issued"), 1),
        ],
    ),
]
BALANCE = _lt("VI. Balance")
TO_PAY = _lt("VAT due to the State")
TO_RECEIVE = _lt("Amount due by the State")

GRIDS = {grid.code: grid for _name, grids in FRAMES for grid in grids}
TAGS = {tag: grid for grid in GRIDS.values() for tag in grid.tags}
DUE = ("54", "55", "56", "57", "61", "63")
DEDUCTIBLE = ("59", "62", "64")
TAX = DUE + DEDUCTIBLE


def cents(amount):
    return float_round(amount, precision_digits=2)


def balance(amounts):
    """What is due to the State (above zero: grid 71) or by the State (below: 72)"""
    return cents(
        sum(amounts.get(code, 0.0) for code in DUE)
        - sum(amounts.get(code, 0.0) for code in DEDUCTIBLE)
    )


def month_of(period):
    """The first month of "1m" to "12m" and "1q" to "4q\""""
    number = int(period[:-1])
    return number if period[-1] == "m" else number * 3 - 2


def days_of(year, period):
    first = month_of(period)
    last = first if period[-1] == "m" else first + 2
    return date(year, first, 1), date(year, last, calendar.monthrange(year, last)[1])


def period_of(day, periodicity):
    """(year, period) that a day is in"""
    if periodicity == "month":
        return day.year, f"{day.month}m"
    return day.year, f"{(day.month + 2) // 3}q"


def after(year, period):
    """(year, period) that follows"""
    return period_of(
        days_of(year, period)[1] + timedelta(days=1),
        "month" if period[-1] == "m" else "quarter",
    )


def _holidays(year):
    sunday = easter(year)
    fixed = [(1, 1), (5, 1), (7, 21), (8, 15), (11, 1), (11, 11), (12, 25)]
    return {date(year, *day) for day in fixed} | {
        sunday + timedelta(days=days) for days in (1, 39, 50)
    }


def deadline_of(year, period):
    """The last day to file and to pay: the 25th after a quarter, whatever day that is;
    the 20th after a month, or the next working day (circular 2025/C/6)"""
    following = days_of(year, period)[1] + timedelta(days=1)
    if period[-1] == "q":
        return following.replace(day=25)
    day = following.replace(day=20)
    while day.weekday() > 4 or day in _holidays(day.year):
        day += timedelta(days=1)
    return day
