# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""What Intervat compares when it gets a return, as far as that is published openly.

O to U and the tolerance are the control rules in OCA's ``l10n_be_mis_reports`` (Acsone,
Noviat; OCA/l10n-belgium), the others are warnings that Belgian bookkeeping vendors
describe. None could be checked with the tax office. See ``docs/BELGIUM.md``."""

import re
from collections import namedtuple

from odoo.tools import LazyTranslate

_lt = LazyTranslate(__name__)

TOLERANCE = 62.0

# text: what is wrong when the rule is broken; both sides are functions of the amounts
Rule = namedtuple("Rule", "code text left right both_ways")


def _incoming(amounts):
    return sum(amounts[code] for code in ("81", "82", "83", "84", "85"))


RULES = [
    Rule(
        "O",
        _lt("Grid 54 is not the VAT on grids 01, 02 and 03"),
        lambda a: a["54"],
        lambda a: a["01"] * 0.06 + a["02"] * 0.12 + a["03"] * 0.21,
        True,
    ),
    Rule(
        "P",
        _lt("Grid 55 is more than 21% of grids 84, 86 and 88"),
        lambda a: a["55"],
        lambda a: (a["84"] + a["86"] + a["88"]) * 0.21,
        False,
    ),
    Rule(
        "Q",
        _lt("Grids 56 and 57 are more than 21% of grids 85 and 87"),
        lambda a: a["56"] + a["57"],
        lambda a: (a["85"] + a["87"]) * 0.21,
        False,
    ),
    # OCA has half of these grids, others 21%. The lower one warns in both cases.
    Rule(
        "S",
        _lt("Grid 59 is more than 21% of grids 81 to 85"),
        lambda a: a["59"],
        lambda a: _incoming(a) * 0.21,
        False,
    ),
    Rule(
        "T",
        _lt("Grid 63 is more than 21% of grid 85"),
        lambda a: a["63"],
        lambda a: a["85"] * 0.21,
        False,
    ),
    Rule(
        "U",
        _lt("Grid 64 is more than 21% of grid 49"),
        lambda a: a["64"],
        lambda a: a["49"] * 0.21,
        False,
    ),
    Rule(
        "00",
        _lt("Grid 00 is more than grids 81 to 85"),
        lambda a: a["00"],
        _incoming,
        False,
    ),
]
# (grids with a base, grids that then have VAT)
WITH_VAT = [(("86", "88"), ("55",)), (("87",), ("56", "57"))]


class _Amounts(dict):
    def __missing__(self, code):
        return 0.0


def broken(amounts):
    """[(rule, left, right)] of the rules that the amounts do not follow"""
    amounts, found = _Amounts(amounts), []
    for rule in RULES:
        left, right = rule.left(amounts), rule.right(amounts)
        over = abs(left - right) if rule.both_ways else left - right
        if over >= TOLERANCE:
            found.append((rule, left, right))
    return found


def without_vat(amounts):
    """[(grids with an amount, grids that should have the VAT and are empty)]"""
    amounts = _Amounts(amounts)
    return [
        (bases, taxes)
        for bases, taxes in WITH_VAT
        if any(amounts[code] > 0 for code in bases)
        and not any(amounts[code] for code in taxes)
    ]


def belgian_number(vat):
    """The ten digits of a Belgian VAT number, or False when it is none"""
    digits = re.sub(r"[\s.\-/]", "", (vat or "").upper()).removeprefix("BE")
    if len(digits) == 9:
        digits = "0" + digits
    if not re.fullmatch(r"[01][0-9]{9}", digits):
        return False
    return digits if 97 - int(digits[:8]) % 97 == int(digits[8:]) else False


def foreign_eu_number(vat, country_code, europe):
    """The VAT number has the prefix of another EU country (or Northern Ireland)"""
    number = re.sub(r"[\s.\-/]", "", (vat or "").upper())
    if len(number) < 4:
        return False
    prefix = number[:2] if number[:2].isalpha() else (country_code or "")
    prefix = {"EL": "GR"}.get(prefix, prefix)
    return prefix != "BE" and (prefix in europe or prefix == "XI")
