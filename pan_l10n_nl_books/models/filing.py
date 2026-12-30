# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""The filing rules, as plain functions, each with the Belastingdienst source.

Sources (downloaded 2026-12-10):

[BTW] "Toelichting bij de btw-aangifte (omzetbelasting) 2026 - Voor
      ondernemers in Nederland", Belastingdienst, oktober 2026,
      https://download.belastingdienst.nl/belastingdienst/docs/toelichting_bij_btw_aangifte_ob0731t63fd.pdf
[ICP] "Toelichting bij de opgaaf intracommunautaire prestaties (ICP) 2026 -
      Voor ondernemers in Nederland", Belastingdienst, juni 2026,
      https://download.belastingdienst.nl/belastingdienst/docs/toelichting-digitale-opgaaf-intracomm-pres-ob1291t62fd.pdf

Everything here is to be checked by an accountant before a customer files
with it (README, "Open fiscal questions").
"""

import calendar
import math
from datetime import date

from dateutil.relativedelta import relativedelta

# Rubrieken whose VAT the entrepreneur owes (they add up to 5a, [BTW] "5a
# Verschuldigde btw (rubrieken 1 t/m 4)").
PAYABLE = ("1a", "1b", "1c", "1d", "2a", "4a", "4b")
# The VAT the entrepreneur deducts ([BTW] "5b Voorbelasting").
DEDUCTIBLE = ("5b",)
# Rubrieken with a turnover (omzet) column on the return.
TURNOVER = ("1a", "1b", "1c", "1d", "1e", "2a", "3a", "3b", "3c", "4a", "4b")


def whole_euros(amount, kind):
    """Round an amount of the VAT return to whole euros.

    [BTW] section "Bedragen afronden": "Rond alle bedragen af op hele euro's.
    Dit mag u in uw voordeel doen." So:

    - VAT owed (``payable``) rounds down: floor, which for a negative amount
      (a credit note) also moves in the entrepreneur's favour.
    - VAT deducted (``deductible``) rounds up: ceil.
    - A turnover (``neutral``) changes no tax, so it rounds half up, away
      from zero. Default taken by us; see README.
    """
    if kind == "payable":
        return math.floor(round(amount, 2))
    if kind == "deductible":
        return math.ceil(round(amount, 2))
    if kind == "neutral":
        sign = -1 if amount < 0 else 1
        return sign * math.floor(abs(round(amount, 2)) + 0.5)
    raise ValueError(f"Unknown rounding kind {kind!r}")


def vat_number(partner):
    """Odoo takes "/" for a customer who has none"""
    vat = (partner.vat or "").strip()
    return vat if vat != "/" else ""


def icp_deadline(period_end):
    """Last day an ICP declaration over a period ending on ``period_end`` may
    arrive.

    [ICP] section "Uiterste inzenddatum voor ondernemers in Nederland": "Uw
    opgaaf moet binnen 1 maand na afloop van het gekozen tijdvak bij ons
    binnen zijn", with the table "maart: 30 april", "4e kwartaal: 31 januari
    van het volgende jaar": the last day of the month after the period.
    """
    nxt = period_end + relativedelta(months=1)
    return date(nxt.year, nxt.month, calendar.monthrange(nxt.year, nxt.month)[1])


def icp_kind(tag_name):
    """Which ICP column a Dutch tax tag feeds, or None.

    Odoo's l10n_nl tax report (LGPL, data/account_tax_report_data.xml) splits
    rubriek 3b into three tags: ``3bg`` goods, ``3bs`` services and ``3bt``
    ABC (triangular) supplies. [BTW] question 3b: "Het bedrag dat u bij deze vraag
    invult, moet u specificeren in de opgaaf ICP." [ICP] section "3 Gegevens ICP":
    goods and services per customer at 3a, "ABC-leveringen waarvoor u de
    vereenvoudigde regeling gebruikt" at 3b.
    """
    name = (tag_name or "").lstrip("+-").strip().lower()
    if not name.startswith("3b") or "omzet" not in name:
        return None
    suffix = name[2:3]
    return {"g": "goods", "s": "services", "t": "abc"}.get(suffix, "goods")
