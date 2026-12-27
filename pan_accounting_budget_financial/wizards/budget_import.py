# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

import base64
import io
import math
import re
from datetime import date, datetime

import openpyxl
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools.misc import clean_context

MOST_ROWS = 10000


class FinancialBudgetImport(models.TransientModel):
    _name = "pan.financial.budget.import"
    _description = "Import a Budget from Excel"

    budget_id = fields.Many2one(
        "mis.budget.by.account", string="Budget", required=True, ondelete="cascade"
    )
    current = fields.Binary(string="Current Amounts", compute="_compute_current")
    current_name = fields.Char(compute="_compute_current")
    file = fields.Binary(string="Excel File", attachment=False)
    file_name = fields.Char()

    @api.depends("budget_id")
    def _compute_current(self):
        for window in self:
            name = re.sub(r"[^\w .-]", "_", window.budget_id.name or "")
            window.current_name = f"{name}.xlsx"
            window.current = window.budget_id and base64.b64encode(window._pan_write())

    def _pan_write(self):
        """The file to fill in: every account, and the months of the budget."""
        budget = self.budget_id
        company = budget.company_id
        book = openpyxl.Workbook()
        sheet = book.active
        sheet.append(
            [
                self.env._("Account"),
                self.env._("Account Name"),
                *(start for start, _end in budget._pan_months()),
            ]
        )
        for cell in sheet[1]:
            cell.font = Font(bold=True)
            if cell.column > 2:
                cell.number_format = "mmm yyyy"
        lines = {line.account_id: line for line in budget.pan_line_ids}
        accounts = self.env["account.account"].with_company(company)
        accounts = accounts.search(
            [
                *accounts._check_company_domain(company),
                ("internal_group", "in", ("income", "expense")),
            ]
        ) | accounts.concat(*lines)
        for account in accounts.sorted(lambda a: a.code or ""):
            line = lines.get(account)
            amounts = line._pan_month_amounts() if line else []
            sheet.append([account.code, account.name, *(a or None for a in amounts)])
            for cell in sheet[sheet.max_row][:2]:
                # A name that starts with = is no formula.
                cell.data_type = "s"
        for column in range(1, sheet.max_column + 1):
            sheet.column_dimensions[get_column_letter(column)].width = (
                40 if column == 2 else 12
            )
        sheet.freeze_panes = "C2"
        out = io.BytesIO()
        book.save(out)
        return out.getvalue()

    def action_import(self):
        self.ensure_one()
        self.budget_id._pan_check_draft()
        self.budget_id.with_context(clean_context(self.env.context))._pan_set_lines(
            self._pan_read()
        )
        return {"type": "ir.actions.act_window_close"}

    def _pan_rows(self):
        if not self.file:
            raise UserError(self.env._("Choose an Excel file."))
        content = base64.b64decode(self.file)
        try:
            # Once for the results of formulas, once to see which cells are formulas.
            books = [
                openpyxl.load_workbook(io.BytesIO(content), data_only=results)
                for results in (True, False)
            ]
            sheets = [book.worksheets[0] for book in books]
        except Exception as error:
            raise UserError(self.env._("This is not an Excel file (.xlsx).")) from error
        if sheets[0].max_row > MOST_ROWS:
            raise UserError(self.env._("The file has more than %s rows.", MOST_ROWS))
        return [list(sheet.iter_rows(values_only=True)) for sheet in sheets]

    def _pan_month_of(self, value):
        """The first day of the month above a column, or nothing."""
        if isinstance(value, datetime | date):
            return date(value.year, value.month, 1)
        text = str(value).strip()
        if match := re.fullmatch(r"(\d{4})[-/.](\d{1,2})", text):
            year, month = map(int, match.groups())
        elif match := re.fullmatch(r"(\d{1,2})[-/.](\d{4})", text):
            month, year = map(int, match.groups())
        else:
            return None
        return date(year, month, 1) if 1 <= month <= 12 and year else None

    def _pan_columns(self, head):
        """{column: number of the month}, or {column: None} for one with the whole
        budget."""
        places = {
            date(start.year, start.month, 1): number
            for number, (start, _end) in enumerate(self.budget_id._pan_months())
        }
        used = [
            (column, value)
            for column, value in enumerate(head)
            if column > 1 and value not in (None, "")
        ]
        if len(used) == 1 and not self._pan_month_of(used[0][1]):
            return {used[0][0]: None}
        columns = {}
        for column, value in used:
            number = places.get(self._pan_month_of(value))
            if number is None or number in columns.values():
                raise UserError(
                    self.env._(
                        "Column %(column)s: %(name)s is not a month of this budget, or it "
                        "is there twice.",
                        column=get_column_letter(column + 1),
                        name=value,
                    )
                )
            columns[column] = number
        if not columns:
            raise UserError(
                self.env._(
                    "The first row needs the months from column C on, or one column with "
                    "the amounts of the whole budget."
                )
            )
        return columns

    def _pan_read(self):
        """{account: amounts per month}. One mistake and nothing is imported."""
        rows, formulas = self._pan_rows()
        columns = self._pan_columns(rows[0] if rows else [])
        budget = self.budget_id
        Account = self.env["account.account"].with_company(budget.company_id)
        accounts = {
            account.code: account
            for account in Account.search(
                [
                    *Account._check_company_domain(budget.company_id),
                    ("account_type", "!=", "off_balance"),
                ]
            )
            if account.code
        }
        result, mistakes = {}, []
        for number, (row, raw) in enumerate(zip(rows[1:], formulas[1:]), 2):
            code = row[0]
            if isinstance(code, float) and code.is_integer():
                code = int(code)
            code = str(code if code is not None else "").strip()
            cells = {column: row[column] for column in columns}
            if not code:
                if any(value not in (None, "") for value in cells.values()):
                    mistakes.append(self.env._("Row %s: no account.", number))
                continue
            account = accounts.get(code)
            if not account:
                mistakes.append(
                    self.env._(
                        "Row %(row)s: no account %(code)s.", row=number, code=code
                    )
                )
                continue
            if account in result:
                mistakes.append(
                    self.env._(
                        "Row %(row)s: account %(code)s is there twice.",
                        row=number,
                        code=code,
                    )
                )
                continue
            amounts = [0] * len(budget._pan_months())
            for column, value in cells.items():
                amount = 0 if value in (None, "") else value
                formula = value is None and raw[column] is not None
                if (
                    formula
                    or isinstance(amount, bool)
                    or not isinstance(amount, int | float)
                    or not math.isfinite(amount)
                ):
                    mistakes.append(
                        self.env._(
                            "Cell %(cell)s: %(value)s is not an amount.",
                            cell=f"{get_column_letter(column + 1)}{number}",
                            value=raw[column],
                        )
                    )
                elif columns[column] is None:
                    amounts = budget._pan_spread(amount)
                else:
                    amounts[columns[column]] = amount
            result[account] = amounts
        if mistakes:
            shown = mistakes[:20]
            if len(mistakes) > len(shown):
                shown.append(self.env._("And %s more.", len(mistakes) - len(shown)))
            raise UserError("\n".join(shown))
        if not result:
            raise UserError(self.env._("There are no amounts in this file."))
        # An account of the list that nobody filled in does not become a line.
        there = budget.pan_line_ids.account_id
        return {
            account: amounts
            for account, amounts in result.items()
            if any(amounts) or account in there
        }
