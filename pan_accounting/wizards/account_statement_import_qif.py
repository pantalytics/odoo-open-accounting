# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""QIF, the old Quicken format. It names no bank account, no currency and not how it
writes a date or an amount. The OCA module for it reads 75,46 as 7546, the 5th of June as
the 6th of May, and stops at a journal without a currency of its own, so this is a reader."""

import re
from datetime import date

from odoo import models
from odoo.exceptions import UserError
from odoo.tools.misc import get_lang

IS_QIF = re.compile(rb"\s*!(type|account|option|clear)\b", re.IGNORECASE)
ACCOUNTS = ("bank", "ccard", "cash")
# 31/12/2026, 12/31'26, 2026-12-31, 1/ 5/26
DAY = re.compile(r"(\d{4}|\d{1,2})\s*([/.-])\s*(\d{1,2})\s*[/.'-]\s*(\d{4}|\d{1,2})")


class AccountStatementImport(models.TransientModel):
    _inherit = "account.statement.import"

    def _parse_file(self, data_file):
        if self.sheet_mapping_id or not IS_QIF.match(data_file.lstrip(b"\xef\xbb\xbf")):
            return super()._parse_file(data_file)
        journal = self.env["account.journal"].browse(self.env.context.get("journal_id"))
        currency = (
            self._pan_currency(journal) if journal else self.env.company.currency_id
        )
        records = self._pan_qif_records(data_file)
        days = self._pan_qif_days([record.get("D", "") for record in records])
        statement, transactions = {}, []
        for number, (record, day) in enumerate(zip(records, days, strict=True)):
            amount = self._pan_qif_amount(
                record.get("T") or record.get("U") or "", currency
            )
            payee, memo = record.get("P", ""), record.get("M", "")
            # Quicken opens an account with its balance, as if it were a transaction
            if not number and payee.lower() == "opening balance":
                statement["balance_start"] = amount
                continue
            transactions.append(
                {
                    "date": day,
                    "amount": amount,
                    "payment_ref": ": ".join(dict.fromkeys(filter(None, (payee, memo))))
                    or record.get("N")
                    or "/",
                    "partner_name": payee or False,
                    "ref": record.get("N") or False,
                }
            )
        return (
            currency.name,
            None,
            [{**statement, "pan_qif": True, "transactions": transactions}],
        )

    def _complete_stmts_vals(self, stmts_vals, journal, account_number):
        """OCA's QIF module takes the first contact with the text of the bank in its name
        as known. A name is a suggestion, and that is made when the line is booked."""
        res = super()._complete_stmts_vals(stmts_vals, journal, account_number)
        for st_vals in res:
            if st_vals.pop("pan_qif", False):
                for line in st_vals["transactions"]:
                    line.pop("partner_id", None)
        return res

    def _pan_qif_records(self, data_file):
        try:
            text = data_file.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data_file.decode("cp1252", errors="replace")
        records, record, section, accounts = [], {}, "", 0
        for line in filter(None, map(str.strip, text.splitlines())):
            if line[0] == "!":
                kind, _colon, name = line[1:].lower().partition(":")
                if kind == "type":
                    section = name.strip()
                    accounts += section in ACCOUNTS
                elif kind == "account":
                    section = kind
                record = {}
            elif section not in ACCOUNTS:
                continue
            elif line[0] == "^":
                if record:
                    records.append(record)
                record = {}
            else:
                record.setdefault(line[0], line[1:].strip())
        if not accounts:
            raise UserError(
                self.env._("This QIF file has no transactions of a bank account.")
            )
        if accounts > 1:
            raise UserError(
                self.env._(
                    "This QIF file has several bank accounts. Download a file for each."
                )
            )
        if record:
            raise UserError(
                self.env._("The last transaction of this file is not complete.")
            )
        return records

    def _pan_qif_days(self, texts):
        """One file writes its dates in one way. The day is the number above twelve. When
        there is none, 31-12 and 31.12 have the day first, and with a slash it is as the
        user writes a date."""
        found = []
        for text in texts:
            match = DAY.fullmatch(text)
            if not match:
                raise UserError(self.env._("This is not a date: %s", text or "-"))
            first, separator, second, third = match.groups()
            found.append((int(first), int(second), int(third), separator, len(first)))
        if any(first > 12 for first, *_rest, size in found if size < 3):
            day_first = True
        elif any(second > 12 for _f, second, *_rest, size in found if size < 3):
            day_first = False
        elif any(separator != "/" for *_rest, separator, _size in found):
            day_first = True
        else:
            order = get_lang(self.env).date_format
            day_first = order.find("%d") < order.find("%m")
        days = []
        for text, (first, second, third, _separator, size) in zip(
            texts, found, strict=True
        ):
            if size > 2:
                year, month, day = first, second, third
            elif day_first:
                day, month, year = first, second, third
            else:
                month, day, year = first, second, third
            try:
                days.append(date(year + 2000 if year < 100 else year, month, day))
            except ValueError as error:
                raise UserError(self.env._("This is not a date: %s", text)) from error
        return days

    def _pan_qif_amount(self, text, currency):
        """1,234.56 and 1.234,56: the last separator is the decimal one, unless there are
        three digits behind it"""
        plain = re.sub(r"[\s'\u2019]", "", text)
        match = re.fullmatch(r"([+-]?)(\d[\d.,]*|[.,]\d+)", plain)
        if not match:
            raise UserError(self.env._("This is not an amount: %s", text or "-"))
        sign, digits = match.groups()
        whole, decimals = digits, ""
        if tail := re.search(
            rf"[.,](\d{{1,{max(currency.decimal_places, 2)}}})$", digits
        ):
            whole, decimals = digits[: tail.start()], tail.group(1)
        parts = re.split(r"[.,]", whole)
        if len(parts) > 1 and any(len(part) != 3 for part in parts[1:]):
            raise UserError(self.env._("This is not an amount: %s", text))
        return float(f"{sign}{''.join(parts) or 0}.{decimals or 0}")
