# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

import codecs
import csv
import re
from datetime import date, datetime
from io import StringIO

import chardet

from odoo import api, models
from odoo.exceptions import UserError
from odoo.tools import float_compare

UTF16 = (codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)
# 1.234,56 and -12.00 and 12,00- and (12,00), with or without € or EUR
AMOUNT = re.compile(
    r"(EUR|[A-Z]{3}|[^\w\s.,'()+-])?\s*\(?\s*[-+]?\s*(EUR|[^\w\s.,'()+-])?\s*"
    r"[.,]?\d[\d.,'\s]*[-+]?\s*\)?\s*([A-Z]{3}|[^\w\s.,'()+-])?"
)


SIDE = "debit_credit_column"


class AccountStatementImportSheetParser(models.TransientModel):
    _inherit = "account.statement.import.sheet.parser"

    def _get_sheet_type(self, data_file):
        """OCA asks what kind of file this is, and does not know a text in Windows-1252,
        which is what many banks and Excel write."""
        if not data_file.strip():
            raise UserError(self.env._("This file is empty."))
        kind = super()._get_sheet_type(data_file)
        if kind:
            return kind
        if b"\0" in data_file and not data_file.startswith(UTF16):
            raise UserError(
                self.env._("Import a CSV or an XLSX file. Save another sheet as XLSX.")
            )
        return "csv"

    @api.model
    def parse(self, data_file, mapping, filename):
        """The column names are a header line. With 0, the default, OCA read them as a
        transaction in every Excel file, and one line of the footer in a CSV file."""
        if not mapping.no_header and mapping.header_lines_skip_count < 1:
            mapping.sudo().header_lines_skip_count = 1
        return super().parse(data_file, mapping, filename)

    def _pan_decode(self, mapping, data_file):
        """UTF-8 when it is valid UTF-8, else the encoding of the mapping, else a guess.
        OCA always guesses, and takes UTF-8 with one special character in it for
        Windows-1252."""
        if data_file.startswith(UTF16):
            return data_file.decode("utf-16")
        try:
            return data_file.decode("utf-8-sig")
        except UnicodeDecodeError:
            chosen = mapping.file_encoding
        if not chosen or chosen.startswith("utf"):
            guess = chardet.detect(data_file)
            sure = guess["encoding"] and guess["confidence"] > 0.8
            chosen = guess["encoding"] if sure else "windows-1252"
        return data_file.decode(chosen, errors="replace")

    def _parse_lines_csv(self, mapping, data_file, currency_code):
        """OCA counts the lines of a file in its own way: with the line ends of an old
        Mac it saw one line, and booked nothing. Give it one line per transaction."""
        text = self._pan_decode(mapping, data_file)
        options = {"quotechar": mapping.quotechar or '"'}
        if delimiter := mapping._get_column_delimiter_character():
            options["delimiter"] = delimiter
        clean = StringIO(newline="")
        writer = csv.writer(clean, lineterminator="\n", **options)
        for row in csv.reader(StringIO(text.strip("\r\n"), newline=None), **options):
            writer.writerow([" ".join(value.splitlines()) for value in row])
        data_file = codecs.BOM_UTF8 + clean.getvalue().encode()
        return super()._parse_lines_csv(mapping, data_file, currency_code)

    def _get_xlsx_row_values(self, mapping, xlsx, rows, label_line):
        """A number in Excel has no separators. OCA wrote it with a dot and read it with
        the separators of the mapping, so with a comma for decimals 1234.5 became 12345.
        And an empty cell was the word None."""
        decimal = mapping._get_float_separators()[1]
        parsed = []
        for row in rows:
            values = []
            for cell in xlsx[row][mapping.offset_column :]:
                value = cell.value
                if value is None:
                    value = ""
                elif isinstance(value, bool):
                    value = str(value)
                elif isinstance(value, date):
                    value = value.strftime(mapping.timestamp_format)
                elif isinstance(value, int | float) and decimal:
                    whole = float(value).is_integer()
                    value = str(int(value)) if whole else f"{value:.6f}".rstrip("0")
                    value = value.replace(".", decimal)
                values.append(str(value))
            parsed.append(values)
        return parsed

    def _get_column_indexes(self, header, column_name, mapping):
        for name in (mapping[column_name] or "").split(","):
            if name and not mapping.no_header and name not in header:
                self._pan_check_delimiter(header, name, mapping)
                raise UserError(
                    self.env._(
                        "There is no column %(name)s in this file. Its columns are: "
                        "%(columns)s",
                        name=name,
                        columns=", ".join(filter(None, header)),
                    )
                )
        return super()._get_column_indexes(header, column_name, mapping)

    def _pan_check_delimiter(self, header, name, mapping):
        """The column is there when the header is split at another sign"""
        own = mapping._get_column_delimiter_character()
        if not own:
            return
        line = own.join(header)
        names = dict(mapping._fields["delimiter"]._description_selection(self.env))
        for other in names:
            sign = mapping.new({"delimiter": other})._get_column_delimiter_character()
            if not sign or sign == own:
                continue
            options = {"delimiter": sign, "quotechar": mapping.quotechar or '"'}
            if name in next(csv.reader([line], **options), []):
                raise UserError(
                    self.env._(
                        "The columns of this file are separated by %(found)s, and the "
                        "mapping %(mapping)s has %(own)s.",
                        found=names[other],
                        mapping=mapping.name,
                        own=names[mapping.delimiter],
                    )
                )

    def _parse_one_line(self, mapping, currency_code, values, columns):
        """Say on which line of the file it is"""
        try:
            return self._pan_parse_one_line(mapping, currency_code, values, columns)
        except UserError as error:
            rows = self.env.context.get("pan_rows") or []
            if values not in rows:
                raise
            line = rows.index(values) + mapping.header_lines_skip_count + 1
            raise UserError(
                self.env._("Line %(line)s: %(error)s", line=line, error=error)
            ) from error

    def _pan_check_amounts(self, values, columns):
        """OCA drops what is no digit: "1e3" was 13, and nothing at all was 0"""
        found = {
            name: self._get_values_from_column(values, columns, name)
            for name in (
                "amount_column",
                "amount_debit_column",
                "amount_credit_column",
                "balance_column",
                "original_amount_column",
            )
        }
        for name, value in found.items():
            if not isinstance(value, str) or not value.strip():
                continue
            # "-" in the column for paid or received: nothing was
            if value.strip() in ("-", "--") and name != "amount_column":
                continue
            if not AMOUNT.fullmatch(value.replace("\N{MINUS SIGN}", "-").strip()):
                raise UserError(self.env._("%s is not an amount.", value))
        if not any(
            value.strip() if isinstance(value, str) else value is not None
            for name, value in found.items()
            if name.startswith("amount_")
        ):
            raise UserError(self.env._("There is no amount."))

    def _pan_parse_one_line(self, mapping, currency_code, values, columns):
        """Any other word than the one for debit was money that came in"""
        side = self._get_values_from_column(values, columns, SIDE)
        words = (mapping.debit_value, mapping.credit_value)
        # The mapping says Af, and the file says AF
        same = [w for w in words if w and side and w.lower() == side.lower()]
        if side not in words and len(same) == 1 and len(columns[SIDE]) == 1:
            values = list(values)
            values[columns[SIDE][0]] = side = same[0]
        if side is not None and any(values) and side not in words:
            raise UserError(
                self.env._(
                    "%(value)s is not the debit value nor the credit value of "
                    "%(mapping)s.",
                    value=side or '""',
                    mapping=mapping.name,
                )
            )
        day = self._get_values_from_column(values, columns, "timestamp_column")
        if isinstance(day, str):
            try:
                datetime.strptime(day, mapping.timestamp_format)
            except ValueError as error:
                raise UserError(
                    self.env._(
                        "%(value)s does not fit the date format %(format)s of "
                        "%(mapping)s.",
                        value=day or '""',
                        format=mapping._pan_date_words(),
                        mapping=mapping.name,
                    )
                ) from error
        self._pan_check_amounts(values, columns)
        return super()._parse_one_line(mapping, currency_code, values, columns)

    def _parse_decimal(self, value, mapping):
        """With dot for thousands, OCA reads 1234.56 as 123456. A thousands separator
        has three digits after it, or the mapping does not fit the file. OCA also drops
        what makes an amount negative in a file from a spreadsheet: (12.34) and a real
        minus sign."""
        if isinstance(value, str):
            value = value.replace("\N{MINUS SIGN}", "-")
            if between := re.search(r"\(([^()]*\d[^()]*)\)", value):
                return -abs(self._parse_decimal(between[1], mapping))
            if after := re.fullmatch(r"([^-+]*\d[^-+]*)([-+])[^\d]*", value):
                amount = self._parse_decimal(after[1], mapping)
                return -amount if after[2] == "-" else amount
        thousands, decimal = mapping._get_float_separators()
        # A mapping without one: OCA drops the other sign, so 1234.56 became 123456
        thousands = thousands or {",": ".", ".": ","}.get(decimal)
        if isinstance(value, str) and thousands:
            whole, *rest = value.split(decimal) if decimal else [value]
            groups = re.sub(rf"[^\d{re.escape(thousands)}]", "", whole).split(thousands)
            if any(len(group) != 3 for group in groups[1:]) or any(
                thousands in part for part in rest
            ):
                raise UserError(
                    self.env._(
                        "%(value)s does not fit the thousands and decimals separators "
                        "of %(mapping)s.",
                        value=value,
                        mapping=mapping.name,
                    )
                )
        return super()._parse_decimal(value, mapping)

    def _parse_rows(self, mapping, currency_code, data, columns):
        """Many banks put the newest transaction first. OCA sorts by day only, and then
        takes the balance of the wrong transaction as the opening and closing balance."""
        rows = list(data[0])
        stripped = [
            [value.strip() if isinstance(value, str) else value for value in row]
            for row in rows
        ]
        parser = self.with_context(pan_rows=stripped)
        lines = super(AccountStatementImportSheetParser, parser)._parse_rows(
            mapping, currency_code, (rows, *data[1:]), columns
        )
        if not lines and columns["currency_column"]:
            found = {
                self._get_values_from_column(row, columns, "currency_column").strip()
                for row in rows
                if any(row)
            }
            if found - {currency_code, ""}:
                raise UserError(
                    self.env._(
                        "This file is in %(found)s and the bank journal in %(own)s.",
                        found=", ".join(sorted(found)),
                        own=currency_code,
                    )
                )
        if len(lines) > 1 and self._pan_newest_first(mapping, lines):
            lines.reverse()
        return lines

    def _pan_newest_first(self, mapping, lines):
        first, last = lines[0]["timestamp"], lines[-1]["timestamp"]
        if first != last or not mapping.balance_column:
            return first > last
        # All on one day: the balance after each transaction tells the order.
        newer, older = lines[0], lines[1]
        return (
            float_compare(older["balance"] + newer["amount"], newer["balance"], 2) == 0
            and float_compare(newer["balance"] + older["amount"], older["balance"], 2)
            != 0
        )
