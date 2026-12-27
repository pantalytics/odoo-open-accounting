# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""Is the account number in a bank file that of a journal? Never on a part of it."""

import re

# What banks write when they have no number
NO_NUMBER = ("NOTPROVIDED",)
IBAN = re.compile(r"[A-Z]{2}[0-9]{2}[0-9A-Z]{11,30}")


def clean_number(value):
    """Odoo's own cleaning leaves an underscore, and what is only punctuation is none"""
    number = re.sub(r"[\W_]+", "", value or "").upper()
    return "" if number in NO_NUMBER else number


def is_iban(number):
    if not IBAN.fullmatch(number):
        return False
    digits = "".join(str(int(char, 36)) for char in number[4:] + number[:4])
    return int(digits) % 97 == 1


def without_currency(number, currency):
    """Some banks write NL91ABNA0417164300EUR, and so do some journals"""
    code = (currency or "").upper()
    if code and number.endswith(code) and is_iban(number[: -len(code)]):
        return number[: -len(code)]
    return number


def is_same_account(number, own):
    """The same number, or all of the national number in the IBAN of the journal"""
    if number == own:
        return True
    if not is_iban(own):
        return False
    country, national = own[:2], own[4:]
    if country == "BE":
        return number == national and (int(number[:10]) % 97 or 97) == int(number[10:])
    # A Dutch account number is ten digits, after the four letters of the bank
    if country == "NL" and re.fullmatch("[0-9]{10}", number):
        return number == national[4:]
    return number == national
