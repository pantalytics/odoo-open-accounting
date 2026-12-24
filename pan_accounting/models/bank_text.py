# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""What a bank text and a reference say. PostgreSQL has the same rules for what is between
words (see SEPARATORS), so a text is cut in the same way on both sides."""

import re
import string

from stdnum import iso11649

from odoo.addons.account.tools.structured_reference import (
    is_valid_structured_reference_nl,
)

# So many letters and digits, or it is not a number
MIN_NUMBER = 4
# "+++090/9337/55493+++" is three words, a Dutch betalingskenmerk four
MAX_WORDS = 8
UPPER, LOWER = string.ascii_uppercase, string.ascii_lowercase
# All of ASCII that is no letter or digit, and the spaces and dashes of a word processor
SEPARATORS = r"[\x01-\x2f\x3a-\x40\x5b-\x60\x7b-\x7f\u00a0\u2013\u2014\u2212]+"
_SEPARATORS = re.compile(SEPARATORS)
_LOWER = str.maketrans(UPPER, LOWER)

_YEAR = r"(?:19|20)\d\d"
_MONTH, _DAY = r"(?:0?[1-9]|1[0-2])", r"(?:0?[1-9]|[12]\d|3[01])"
_MM, _DD = r"(?:0[1-9]|1[0-2])", r"(?:0[1-9]|[12]\d|3[01])"
_DATE = re.compile(
    r"(?<!\d)(?:"
    + "|".join(
        (
            rf"{_DAY}[-/. ]{_MONTH}[-/. ](?:{_YEAR}|\d\d)",
            rf"{_YEAR}[-/. ]{_MONTH}[-/. ]{_DAY}",
            rf"{_YEAR}{_MM}{_DD}",
            rf"{_DD}{_MM}{_YEAR}",
            rf"{_MONTH}[-/. ]{_YEAR}",
            rf"{_YEAR}[-/. ]?{_MONTH}",
            _YEAR,
        )
    )
    + r")(?!\d)"
)


def words(text):
    return [w for w in _SEPARATORS.split((text or "").translate(_LOWER)) if w]


def plain(text):
    return "".join(words(text))


def numbers(text):
    """Each word with a digit, and each row of words with one: a customer types
    INV/2026/00012 as "inv 2026 00012"."""
    found = words(text)
    return {
        number
        for start in range(len(found))
        for end in range(start + 1, min(start + MAX_WORDS, len(found)) + 1)
        if len(number := "".join(found[start:end])) >= MIN_NUMBER
        and any(char in string.digits for char in number)
    }


def tells_apart(reference):
    """Without the dates and years in it, a number is left. "Q4 2026", "week 51" and
    "décembre 2026" say when, in whatever language, and not which invoice."""
    return bool(re.search(r"\d{3}", _DATE.sub(" ", reference or "")))


def has_letters(reference):
    return bool(re.search("[a-z]", plain(reference)))


def has_check_number(reference):
    """A structured reference: Belgian, ISO 11649 or a Dutch betalingskenmerk"""
    number = plain(reference)
    if number.startswith("rf"):
        return iso11649.is_valid(number)
    if not re.fullmatch(r"[0-9]{9,16}", number) or not number.strip("0"):
        return False
    if len(number) == 12 and int(number[10:]) == (int(number[:10]) % 97 or 97):
        return True
    # The second digit of a short one is the length of what follows
    if len(number) < 15 and int(number[1]) != (len(number) - 2) % 10:
        return False
    return is_valid_structured_reference_nl(number)


def ends_with(reference, word):
    """00009 is the end of the number INV/2026/00009, and of nothing in INV/2026/9"""
    tail = re.search(r"[0-9]*$", plain(reference))[0]
    return tail.endswith(word) and plain(reference) != word
