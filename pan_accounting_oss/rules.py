# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""The rules of the One Stop Shop (Union scheme) as plain functions, each with its source.

Sources (read 2026-12-27):

[GUIDE] "Guide to the VAT One Stop Shop", European Commission, July 2026, with the rules
        that start on 1 January 2027,
        https://vat-one-stop-shop.ec.europa.eu/document/download/55f4ec9d-83e6-4942-9e8d-11d44c243087_en?filename=OSS+Guidelines_revised_1Jan2027_0.pdf
        Its annex 3 is annex III of Implementing Regulation (EU) 2020/194,
        https://eur-lex.europa.eu/eli/reg_impl/2020/194/oj
[NOTES] "Explanatory Notes on VAT e-commerce rules", European Commission, same revision,
        https://vat-one-stop-shop.ec.europa.eu/document/download/774b31ca-03c6-4fb1-8209-9e447aeeb1e9_en?filename=Explanatory+Notes_revised_1Jan2027_0.pdf
[DIR]   VAT Directive 2006/112/EC, https://eur-lex.europa.eu/eli/dir/2006/112/oj
[NL]    "Btw melden via het eenloketsysteem", Belastingdienst,
        https://www.belastingdienst.nl/wps/wcm/connect/nl/btw/content/btw-melden-eenloketsysteem
[TEDB]  "Taxes in Europe Database", European Commission, asked per month for 2023-01 to
        2027-01, https://ec.europa.eu/taxation_customs/tedb/
[ECB]   Euro foreign exchange reference rates, https://data-api.ecb.europa.eu
"""

from datetime import date

from dateutil.relativedelta import relativedelta

# [GUIDE] "within three years of the date on which the initial return had to be submitted"
YEARS_TO_CORRECT = 3
# [DIR] article 59c: "does not in the current calendar year exceed EUR 10 000 ... nor did it
# do so in the course of the preceding calendar year"
THRESHOLD = 10000
# [DIR] article 59c(4): in another currency at the rate of the ECB on the day the Directive
# (EU) 2017/2455 was adopted. [ECB] of 5 December 2017, units for one euro.
THRESHOLD_RATES = {
    "CZK": 25.653,
    "DKK": 7.4415,
    "HUF": 313.96,
    "PLN": 4.202,
    "RON": 4.6337,
    "SEK": 9.968,
}

# [TEDB] {country: [(first day, standard rate, other rates)]}, mainland only. The first row
# is what was there on 1 January 2023.
_START = date(2023, 1, 1)
RATES = {
    "AT": [(_START, 20, (10, 13)), (date(2026, 7, 1), 20, (4.9, 10, 13))],
    "BE": [(_START, 21, (6, 12))],
    "BG": [(_START, 20, (9,))],
    "CY": [(_START, 19, (5, 9)), (date(2024, 1, 1), 19, (3, 5, 9))],
    "CZ": [(_START, 21, (10, 15)), (date(2024, 1, 1), 21, (12,))],
    "DE": [(_START, 19, (7,))],
    "DK": [(_START, 25, ())],
    "EE": [
        (_START, 20, (5, 9)),
        (date(2024, 1, 1), 22, (5, 9)),
        (date(2025, 1, 1), 22, (9, 13)),
        (date(2025, 7, 1), 24, (9, 13)),
    ],
    "ES": [(_START, 21, (2, 4, 5, 7.5, 10)), (date(2025, 1, 1), 21, (4, 10))],
    "FI": [
        (_START, 24, (10, 14)),
        (date(2024, 9, 1), 25.5, (10, 14)),
        (date(2026, 1, 1), 25.5, (10, 13.5)),
    ],
    "FR": [(_START, 20, (2.1, 5.5, 10))],
    "GR": [(_START, 24, (6, 13)), (date(2024, 1, 1), 24, (4, 6, 13))],
    "HR": [(_START, 25, (5, 13))],
    "HU": [(_START, 27, (5, 18))],
    "IE": [(_START, 23, (4.8, 9, 13.5))],
    "IT": [(_START, 22, (4, 5, 10))],
    "LT": [(_START, 21, (5, 9)), (date(2026, 1, 1), 21, (5, 12))],
    "LU": [(_START, 16, (3, 7, 13)), (date(2024, 1, 1), 17, (3, 8, 14))],
    "LV": [(_START, 21, (5, 12))],
    "MT": [(_START, 18, (5, 7)), (date(2024, 1, 1), 18, (5, 7, 12))],
    "NL": [(_START, 21, (9,))],
    "PL": [(_START, 23, (5, 8))],
    "PT": [(_START, 23, (6, 13))],
    "RO": [(_START, 19, (5, 9)), (date(2025, 8, 1), 21, (11,))],
    "SE": [(_START, 25, (6, 12))],
    "SI": [(_START, 22, (5, 9.5))],
    "SK": [(_START, 20, (5, 10)), (date(2025, 1, 1), 23, (5, 19))],
}


def quarter_start(day):
    return day.replace(month=(day.month - 1) // 3 * 3 + 1, day=1)


def quarter_end(day):
    return quarter_start(day) + relativedelta(months=3, days=-1)


def quarter_name(day):
    """[GUIDE] annex 3, note 2: "Relates to calendar quarters: Q1.yyyy" """
    return f"Q{(day.month + 2) // 3}.{day.year}"


def due_date(day):
    """[GUIDE] "by the end of the month following the end of the tax period", and "no change
    to the deadline ... if this date falls on the weekend or on a public holiday". The
    payment is due on the same day."""
    return quarter_start(day) + relativedelta(months=4, days=-1)


def may_correct(quarter, today):
    return today <= due_date(quarter) + relativedelta(years=YEARS_TO_CORRECT)


def country_code(code):
    """The European Union writes EL for Greece"""
    return "EL" if code == "GR" else code


def return_reference(code, vat, day):
    """[GUIDE] annex 3, note 1: "country code of MSI/VAT number/period - i.e.
    CZ/xxxxxxxxx/Q1.yyyy". It has to be with the payment."""
    code = country_code(code or "")
    number = "".join(char for char in (vat or "").upper() if char.isalnum())
    if code and number.startswith(code):
        number = number[len(code) :]
    return f"{code}/{number}/{quarter_name(day)}"


def rates_on(country, day):
    """(standard rate, other rates) of a country, or None for what is not in the table"""
    found = None
    for start, standard, others in RATES.get(country, ()):
        if found is None or start <= day:
            found = (standard, others)
    return found


def is_standard(country, rate, day):
    """The return has a standard rate and reduced rates. A rate that is too high for a
    reduced one is a standard rate, perhaps an old one."""
    found = rates_on(country, day)
    return bool(found) and (rate == found[0] or rate > max(found[1], default=0))


def is_known_rate(country, rate, day, newest=None):
    """``newest``: the standard rate in the map of Odoo. One this table never heard of came
    after it."""
    found = rates_on(country, day)
    if not found:
        return True
    if newest and newest not in {row[1] for row in RATES[country]} and rate == newest:
        return True
    return rate == found[0] or rate in found[1]
