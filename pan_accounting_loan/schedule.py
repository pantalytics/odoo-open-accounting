# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""The schedule of a loan, without Odoo."""

from calendar import monthrange

from dateutil.relativedelta import relativedelta


def due_dates(first, months, count, end_of_month=False):
    """Every date from the first one: a 31st comes back after a shorter month."""
    days = [first + relativedelta(months=months * i) for i in range(count)]
    if end_of_month:
        days = [day.replace(day=monthrange(day.year, day.month)[1]) for day in days]
    return days


def amortize(amount, yearly_rate, method, months, count, rounding):
    """[(principal, interest)] per period.

    annuity: the same payment each time; linear: the same principal each time; bullet:
    only interest, and all of the principal at the end. The interest is that of a whole
    period over what is still owed, and the last payment takes what rounding left."""
    rate = yearly_rate / 100 * months / 12
    if method == "annuity":
        payment = rounding(
            amount * rate / (1 - (1 + rate) ** -count) if rate else amount / count
        )
    owed, rows = amount, []
    for number in range(1, count + 1):
        interest = rounding(owed * rate)
        if number == count:
            principal = owed
        elif method == "annuity":
            principal = min(rounding(payment - interest), owed)
        elif method == "linear":
            principal = min(rounding(amount / count), owed)
        else:
            principal = 0.0
        rows.append((principal, interest))
        owed = rounding(owed - principal)
    return rows
