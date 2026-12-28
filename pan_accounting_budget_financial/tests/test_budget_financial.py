# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""What a report should show is counted here day by day from what was typed in."""

import base64
import io
import random
from calendar import monthrange
from datetime import date, timedelta
from fractions import Fraction

import openpyxl
from freezegun import freeze_time
from psycopg2 import IntegrityError

from odoo import Command
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import Form, new_test_user, tagged
from odoo.tools import mute_logger

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

from .. import hooks

DAY = timedelta(days=1)


@tagged("post_install", "-at_install")
class TestBudgetFinancial(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        cls.revenue = cls.company_data["default_account_revenue"]
        cls.expense = cls.company_data["default_account_expense"]
        cls.bank = cls.company_data["default_journal_bank"].default_account_id
        cls.pl = cls.env.ref("pan_accounting.mis_report_pl")
        cls.bs = cls.env.ref("pan_accounting.mis_report_bs")

    def budget(self, start="2024-01-01", end="2024-12-31", lines=(), **vals):
        return self.env["mis.budget.by.account"].create(
            {
                "name": "Budget",
                "date_from": start,
                "date_to": end,
                "company_id": self.company.id,
                "pan_line_ids": [
                    Command.create({"account_id": account.id, "amount": amount})
                    for account, amount in lines
                ],
                **vals,
            }
        )

    def entry(self, day, account, balance, company=None, post=True):
        company = company or self.company
        move = (
            self.env["account.move"]
            .with_company(company)
            .create(
                {
                    "date": day,
                    "journal_id": self.env["account.journal"]
                    .search(
                        [
                            ("type", "=", "general"),
                            ("company_id", "parent_of", company.id),
                        ],
                        limit=1,
                    )
                    .id,
                    "company_id": company.id,
                    "line_ids": [
                        Command.create({"account_id": account.id, "balance": balance}),
                        Command.create(
                            {"account_id": self.bank.id, "balance": -balance}
                        ),
                    ],
                }
            )
        )
        if post:
            move.action_post()
        return move

    def test_cash_flow_statement(self):
        """Its rows ask for entries that moved cash. A budget has no entries."""
        report = self.env.ref(
            "pan_accounting_statements.mis_report_cash_flow", raise_if_not_found=False
        )
        if not report:
            self.skipTest("Without the cash flow statement")
        budget = self.budget(lines=[(self.revenue, 1200), (self.expense, 240)])
        rows = self.compare(budget, "2024-01-01", "2024-03-31", report)
        self.assertEqual(rows["result"][1], 240)
        self.assertFalse(rows["value_changes"][1])
        self.assertEqual(rows["operating"][1], 240)

    def months(self, line):
        count = len(line.budget_id._pan_months())
        return [line[f"month_{number}"] for number in range(1, count + 1)]

    def compare(self, budgets, start, end, report=None):
        """{row: [actual, budget, difference, % ...]}, a row is a name or an account."""
        window = self.env["pan.financial.budget.compare"].create(
            {
                "report_id": (report or self.pl).id,
                "budget_ids": [Command.set(budgets.ids)],
                "date_from": start,
                "date_to": end,
            }
        )
        action = window.action_open()
        self.instance = self.env["mis.report.instance"].browse(action["res_id"])
        matrix = self.instance._compute_matrix()
        rows = {}
        for row in matrix.iter_rows():
            key = (
                self.env["account.account"].browse(row.account_id)
                if row.account_id
                else row.kpi.name
            )
            rows[key] = [
                cell.val if cell and cell.val else 0 for cell in row.iter_cells()
            ]
        return rows

    def assertAmounts(self, found, expected, digits=6):
        self.assertEqual(len(found), len(expected))
        for one, other in zip(found, expected):
            self.assertAlmostEqual(one, float(other), digits)

    # What is typed

    def test_spread(self):
        """The cents that are left over go somewhere, and nowhere twice."""
        budget = self.budget(lines=[(self.expense, 1000), (self.revenue, 0.05)])
        costs, sales = budget.pan_line_ids.sorted("amount", reverse=True)
        self.assertEqual(set(self.months(costs)), {83.33, 83.34})
        self.assertEqual(round(sum(self.months(costs)), 2), 1000)
        self.assertEqual(round(sum(self.months(sales)), 2), 0.05)
        rng = random.Random(3)
        for _ in range(60):
            start = date(2023, rng.randint(1, 12), rng.randint(1, 28))
            end = start + timedelta(days=rng.randint(0, 600))
            amount = rng.randint(-(10**7), 10**7) / 100
            line = self.budget(start, end, [(self.expense, amount)]).pan_line_ids
            parts = self.months(line)
            self.assertEqual(round(sum(parts), 2), amount)
            self.assertEqual(line.amount, amount)
            # Not more than a cent from the share of the month.
            shares, day = {}, start
            while day <= end:
                month = (day.year, day.month)
                shares.setdefault(month, Fraction(0))
                shares[month] += Fraction(1, monthrange(*month)[1])
                day += DAY
            total = sum(shares.values())
            for part, share in zip(parts, shares.values(), strict=True):
                self.assertLess(abs(part - float(share / total) * amount), 0.0101)

    def test_ledger_side(self):
        budget = self.budget(lines=[(self.expense, 1200), (self.revenue, 2400)])
        items = budget.item_ids.grouped("account_id")
        self.assertEqual(set(items[self.expense].mapped("debit")), {100})
        self.assertEqual(set(items[self.revenue].mapped("credit")), {200})
        self.assertEqual(set(items[self.revenue].mapped("pan_amount")), {200})
        self.assertEqual(budget.pan_profit, 1200)

    def test_months(self):
        budget = self.budget("2024-04-01", "2025-03-31", [(self.expense, 1200)])
        line = budget.pan_line_ids
        line.write({"month_1": 50, "month_12": 150.55})
        self.assertEqual(self.months(line), [50, *[100] * 10, 150.55])
        self.assertEqual(line.amount, 1200.55)
        item = budget.item_ids.filtered(lambda i: i.date_from == date(2025, 3, 1))
        self.assertEqual(item.balance, 150.55)
        # The whole and a month in one go: the month counts.
        line.write({"month_1": 0, "amount": 99999})
        self.assertEqual(line.amount, 1150.55)
        line.amount = 12
        self.assertEqual(self.months(line), [1] * 12)
        line.account_id = self.revenue
        self.assertEqual(self.months(line), [1] * 12)
        self.assertEqual(set(budget.item_ids.mapped("balance")), {-1})
        self.assertEqual(budget.item_ids.account_id, self.revenue)
        line.unlink()
        self.assertFalse(budget.item_ids)

    def test_list_per_month(self):
        budget = self.budget("2024-04-01", "2025-03-31", [(self.expense, 1200)])
        action = budget.action_pan_months()
        Line = self.env["pan.financial.budget.line"].with_context(**action["context"])
        arch = Line.get_view(view_type="list")["arch"]
        self.assertIn('string="Apr 2024"', arch)
        self.assertIn('string="Mar 2025"', arch)
        other = self.budget("2026-01-01", "2026-02-28").action_pan_months()
        arch = Line.with_context(**other["context"]).get_view(view_type="list")["arch"]
        self.assertIn('string="Feb 2026"', arch)
        self.assertNotIn("Apr 2024", arch)
        view = "pan_accounting_budget_financial.financial_budget_month_view_list"
        with Form(Line, view) as form:
            form.account_id = self.revenue
            form.amount = 120
            self.assertEqual(form.month_12, 10)
            form.month_1 = 20
            self.assertEqual(form.amount, 130)
        line = budget.pan_line_ids.filtered(lambda li: li.account_id == self.revenue)
        self.assertEqual(self.months(line), [20] + [10] * 11)

    def test_twice_the_same_account(self):
        with (
            mute_logger("odoo.sql_db"),
            self.assertRaises(IntegrityError),
            self.cr.savepoint(),
        ):
            self.budget(lines=[(self.expense, 1), (self.expense, 2)])

    def test_other_period(self):
        budget = self.budget(lines=[(self.expense, 1200)])
        budget.pan_line_ids.month_2 = 300
        copy = budget.copy({"name": "Next year"})
        self.assertEqual(len(copy.item_ids), 12)
        copy.write({"date_from": "2025-01-01", "date_to": "2025-12-31"})
        self.assertEqual(self.months(copy.pan_line_ids), [100, 300, *[100] * 10])
        self.assertEqual(min(copy.item_ids.mapped("date_from")), date(2025, 1, 1))
        self.assertEqual(
            self.months(budget.pan_line_ids), self.months(copy.pan_line_ids)
        )
        copy.write(
            {
                "date_to": "2025-07-31",
                "pan_line_ids": [
                    Command.create({"account_id": self.revenue.id, "amount": 70})
                ],
            }
        )
        costs, sales = copy.pan_line_ids.sorted("amount", reverse=True)
        self.assertEqual(self.months(costs), [200] * 7)
        self.assertEqual(self.months(sales), [10] * 7)
        for wrong in ("2024-01-01", "2027-06-30"):
            with self.assertRaises(ValidationError), self.cr.savepoint():
                copy.date_to = wrong

    def test_open_is_locked(self):
        budget = self.budget(lines=[(self.expense, 1200)])
        budget.action_confirm()
        line, item = budget.pan_line_ids, budget.item_ids[0]
        for change in (
            lambda: line.write({"amount": 5}),
            lambda: line.write({"month_3": 5}),
            lambda: item.write({"balance": 5}),
            lambda: item.unlink(),
            lambda: line.unlink(),
            lambda: budget.write({"date_to": "2024-11-30"}),
            lambda: budget.write(
                {"pan_line_ids": [Command.create({"account_id": self.revenue.id})]}
            ),
            lambda: budget.unlink(),
        ):
            with self.assertRaises(UserError), self.cr.savepoint():
                change()
        budget.action_cancel()
        budget.unlink()
        self.assertFalse(item.exists() or line.exists())

    # Beside the actuals

    def test_random_periods(self):
        """Any period, also one that starts and ends in a month, for two budgets at once,
        in a fiscal year that starts in April."""
        self.company.write({"fiscalyear_last_month": "3", "fiscalyear_last_day": 31})
        rng = random.Random(11)
        accounts = (self.expense, self.revenue)
        sign = {self.expense: 1, self.revenue: -1}
        budgets, daily = [], []
        for number in range(2):
            budget = self.budget("2024-04-01", "2025-03-31", name=f"Budget {number}")
            days = {}
            for account in accounts:
                amounts = [rng.randint(-20000, 90000) / 100 for _ in range(12)]
                self.env["pan.financial.budget.line"].create(
                    {
                        "budget_id": budget.id,
                        "account_id": account.id,
                        **{f"month_{i}": a for i, a in enumerate(amounts, 1)},
                    }
                )
                for index, amount in enumerate(amounts):
                    year, month = 2024 + (index + 3) // 12, (index + 3) % 12 + 1
                    length = monthrange(year, month)[1]
                    for day in range(1, length + 1):
                        days[account, date(year, month, day)] = (
                            Fraction(str(amount)) / length
                        )
            budgets.append(budget)
            daily.append(days)
        entries = []
        for _ in range(40):
            day = date(2024, 1, 1) + timedelta(days=rng.randint(0, 540))
            account, amount = rng.choice(accounts), rng.randint(-5000, 50000) / 100
            posted = rng.random() < 0.85
            self.entry(day, account, amount * sign[account], post=posted)
            if posted:
                entries.append((account, day, Fraction(str(amount))))
        both = budgets[0] | budgets[1]
        periods = [(date(2024, 4, 1), date(2025, 3, 31))]
        for _ in range(12):
            start = date(2024, 2, 1) + timedelta(days=rng.randint(0, 400))
            periods.append((start, start + timedelta(days=rng.randint(0, 200))))
        for start, end in periods:
            rows = self.compare(both, start, end)
            for account in accounts:
                actual = sum(
                    amount
                    for of, day, amount in entries
                    if of == account and start <= day <= end
                )
                expected = [actual]
                for days in daily:
                    plan = sum(
                        amount
                        for (of, day), amount in days.items()
                        if of == account and start <= day <= end
                    )
                    change = (actual - plan) / abs(plan) if plan else 0
                    if abs(change) < Fraction(5, 10000):
                        change = 0
                    expected += [plan, actual - plan, change]
                row = "income" if account == self.revenue else "expense"
                self.assertAmounts(rows[row], expected)
                if any(expected):
                    self.assertAmounts(rows[account], expected)
            self.assertAmounts(
                rows["net"][:2],
                [a - b for a, b in zip(rows["income"][:2], rows["expense"][:2])],
            )

    def test_balance_sheet(self):
        """A balance is that of the books before the budget, plus what is budgeted since."""
        self.entry("2023-06-10", self.revenue, -5000)
        self.entry("2024-01-20", self.revenue, -900)
        budget = self.budget(
            "2024-02-01", "2024-12-31", [(self.bank, 1100), (self.revenue, 1100)]
        )
        half = Fraction(100 * 15, 31)
        rows = self.compare(budget, "2024-03-10", "2024-03-15", self.bs)
        self.assertAmounts(rows[self.bank][:2], [5900, 5900 + 100 + half])
        self.assertAmounts(rows[self.bank][2:3], [-100 - half])
        rows = self.compare(budget, "2024-12-01", "2024-12-31", self.bs)
        self.assertAmounts(rows[self.bank][:2], [5900, 7000])
        self.assertAmounts(rows["result"][:2], [900, 2000])
        # With a budget that balances, so does the balance sheet.
        self.assertAmounts(rows["assets"][:2], rows["passiva"][:2])
        self.assertAmounts(rows["assets"][:2], [5900, 7000])
        # In a new year the result of the budget is that of last year.
        rows = self.compare(budget, "2025-01-01", "2025-01-31", self.bs)
        self.assertAmounts(rows["previous"][:2], [5900, 7000])
        self.assertAmounts(rows["result"][:2], [0, 0])
        # Before the budget there is nothing budgeted.
        rows = self.compare(budget, "2024-01-01", "2024-01-31", self.bs)
        self.assertAmounts(rows[self.bank][:2], [5900, 0])

    def test_drilldown(self):
        budget = self.budget(lines=[(self.expense, 1200)])
        self.compare(budget, "2024-02-10", "2024-03-20")
        column = self.instance.period_ids.filtered("source_mis_budget_by_account_id")
        kpi = self.pl.all_kpi_ids.filtered(lambda k: k.name == "expense")
        action = self.instance.drilldown(
            {
                "period_id": column.id,
                "kpi_id": kpi.id,
                "expr": kpi.expression,
                "account_id": self.expense.id,
            }
        )
        items = self.env[action["res_model"]].search(action["domain"])
        self.assertEqual(
            items.mapped("date_from"), [date(2024, 2, 1), date(2024, 3, 1)]
        )

    def test_names_of_columns(self):
        """Budgets can have the same name, also that of another column."""
        budgets = self.budget() | self.budget() | self.budget(name="Actual")
        self.compare(budgets, "2024-01-01", "2024-12-31")
        names = self.instance.period_ids.mapped("name")
        self.assertEqual(len(names), 10)
        self.assertEqual(len(set(names)), 10)

    @freeze_time("2024-05-20")
    def test_window(self):
        budget = self.budget()
        budget.action_confirm()
        Window = self.env["pan.financial.budget.compare"].with_company(self.company)
        form = Form(Window)
        self.assertEqual(form.report_id, self.pl)
        self.assertEqual(form.budget_ids[:], budget)
        self.assertEqual(
            (form.date_from, form.date_to), (date(2024, 1, 1), date(2024, 5, 20))
        )
        new = Form(self.env["mis.budget.by.account"].with_company(self.company))
        self.assertEqual(
            (new.date_from, new.date_to), (date(2024, 1, 1), date(2024, 12, 31))
        )

    # Copy, import

    def test_copy_actuals(self):
        self.entry("2023-02-28", self.expense, 100.01)
        self.entry("2023-03-01", self.expense, 33.33)
        self.entry("2023-12-31", self.expense, 33.33)
        self.entry("2023-05-05", self.revenue, -1000)
        self.entry("2023-05-06", self.revenue, 100)
        self.entry("2023-05-07", self.revenue, -7777, post=False)
        self.entry("2022-12-31", self.revenue, -5555)
        self.entry("2024-01-01", self.revenue, -5555)
        other = self.company_data["default_account_deferred_expense"]
        budget = self.budget(lines=[(self.expense, 9), (other, 12)])
        window = self.env["pan.financial.budget.copy.actuals"].create(
            {"budget_id": budget.id, "percentage": 5}
        )
        self.assertEqual(
            (window.date_from, window.date_to), (date(2023, 1, 1), date(2023, 12, 31))
        )
        for _twice in range(2):
            window.action_copy()
            lines = {line.account_id: line for line in budget.pan_line_ids}
            costs = self.months(lines[self.expense])
            self.assertEqual(round(sum(costs), 2), 175.0)
            self.assertAlmostEqual(costs[1], 105.01)
            self.assertFalse(any(costs[3:11]))
            sales = self.months(lines[self.revenue])
            self.assertEqual(sales, [0] * 4 + [945] + [0] * 7)
            self.assertEqual(lines[other].amount, 12)
            self.assertNotIn(self.bank, lines)
        window.percentage = -100
        window.action_copy()
        self.assertEqual(budget.pan_profit, 0)
        for wrong in ({"percentage": -101}, {"years": 0}):
            with self.assertRaises(ValidationError), self.cr.savepoint():
                window.write(wrong)

    def test_copy_leap_year(self):
        self.entry("2024-02-29", self.expense, 29)
        for start, end, back in (
            ("2025-02-01", "2025-02-28", 1),
            ("2028-02-01", "2028-02-29", 4),
        ):
            budget = self.budget(start, end)
            self.env["pan.financial.budget.copy.actuals"].create(
                {"budget_id": budget.id, "years": back}
            ).action_copy()
            self.assertEqual(budget.pan_line_ids.amount, 29)

    def file(self, *rows):
        book = openpyxl.Workbook()
        for row in rows:
            book.active.append(row)
        out = io.BytesIO()
        book.save(out)
        return base64.b64encode(out.getvalue())

    def load(self, budget, *rows, file=None):
        self.env["pan.financial.budget.import"].create(
            {"budget_id": budget.id, "file": file or self.file(*rows)}
        ).action_import()

    def test_import(self):
        budget = self.budget("2024-01-15", "2024-03-31", [(self.expense, 9)])
        cost, sale = self.expense.code, self.revenue.code
        self.load(
            budget,
            ["Account", "Name", date(2024, 3, 1), "2024-01", "02-2024"],
            [int(cost), "", 3, 1.25, None],
            [f" {sale} ", "", 30, 10, 20],
            [None, None, None, None, None],
        )
        lines = {line.account_id: line for line in budget.pan_line_ids}
        self.assertEqual(self.months(lines[self.expense]), [1.25, 0, 3])
        self.assertEqual(self.months(lines[self.revenue]), [10, 20, 30])
        self.load(budget, ["Account", "Name", "Year"], [cost, "", 100])
        self.assertEqual(lines[self.expense].amount, 100)
        self.assertEqual(lines[self.revenue].amount, 60)

    def test_import_mistakes(self):
        budget = self.budget(lines=[(self.expense, 9)])
        cost, months = self.expense.code, ["Account", "Name", "2024-01"]
        for rows, text in (
            ([months, ["nope", "", 1]], "Row 2: no account nope"),
            ([months, [cost, "", 1], [cost, "", 2]], "Row 3: account"),
            ([months, [cost, "", "1.000,00"]], "Cell C2"),
            ([months, [cost, "", "=1+1"]], "Cell C2"),
            ([months, [cost, "", True]], "Cell C2"),
            ([months, [None, "", 5]], "Row 2: no account"),
            ([months], "no amounts"),
            ([["Account", "Name"], [cost, ""]], "first row"),
            ([[*months, "2023-01"], [cost, "", 1, 1]], "Column D"),
            ([[*months, "01-2024"], [cost, "", 1, 1]], "Column D"),
            ([[*months, "Total"], [cost, "", 1, 1]], "Column D"),
        ):
            with (
                self.subTest(text),
                self.assertRaisesRegex(UserError, text),
                self.cr.savepoint(),
            ):
                self.load(budget, *rows)
        with self.assertRaisesRegex(UserError, "not an Excel file"):
            self.load(budget, file=base64.b64encode(b"a;b"))
        self.assertEqual(budget.pan_line_ids.amount, 9)

    def test_export_and_back(self):
        budget = self.budget(lines=[(self.expense, 1000), (self.revenue, 55.55)])
        url = budget.action_pan_export()["url"]
        self.assertIn("Budget.xlsx", url)
        window = self.env["pan.financial.budget.import"].browse(int(url.split("/")[4]))
        content = window.current
        sheet = openpyxl.load_workbook(io.BytesIO(base64.b64decode(content))).active
        self.assertEqual(sheet["C1"].value.date(), date(2024, 1, 1))
        other = self.budget()
        self.load(other, file=content)
        self.assertEqual(
            {line.account_id: self.months(line) for line in budget.pan_line_ids},
            {line.account_id: self.months(line) for line in other.pan_line_ids},
        )

    # Companies and rights

    def test_companies(self):
        """The books of the companies the budgets are about, with their branches."""
        branch = self.env["res.company"].create(
            {"name": "Branch", "parent_id": self.company.id}
        )
        stranger = self.setup_other_company()["company"]
        self.env.user.company_ids |= branch
        self.env = self.env(
            context={"allowed_company_ids": (self.company | branch | stranger).ids}
        )
        self.entry("2024-01-10", self.expense, 40)
        self.entry("2024-01-11", self.expense, 2, company=branch)
        budget = self.budget(lines=[(self.expense, 1200)])
        rows = self.compare(budget, "2024-01-01", "2024-01-31")
        self.assertAmounts(rows["expense"], [42, 100, -58, -0.58])
        self.assertNotIn(stranger, self.instance.query_company_ids)
        self.env["pan.financial.budget.copy.actuals"].create(
            {"budget_id": self.budget("2025-01-01", "2025-12-31").id}
        ).action_copy()
        copied = self.env["mis.budget.by.account"].search([], limit=1)
        self.assertEqual(copied.pan_line_ids.amount, 42)
        self.env = self.env(context={"allowed_company_ids": branch.ids})
        rows = self.compare(
            self.budget(lines=[(self.expense, 24)], company_id=branch.id),
            "2024-01-01",
            "2024-01-31",
        )
        self.assertAmounts(rows["expense"][:2], [2, 2])

    def test_company_of_a_budget(self):
        stranger = self.setup_other_company()["company"]
        budget = self.budget(lines=[(self.expense, 1200)])
        with self.assertRaises(UserError):
            budget.company_id = stranger

    def test_rights(self):
        def user(login, group):
            return new_test_user(
                self.env,
                login=login,
                groups=group,
                company_id=self.company.id,
                company_ids=[Command.set(self.company.ids)],
            )

        budget = self.budget(lines=[(self.expense, 1200)])
        self.entry("2024-01-10", self.expense, 40)
        employee = user("pan_f_employee", "base.group_user")
        invoicing = user("pan_f_invoicing", "account.group_account_invoice")
        reader = user("pan_f_reader", "account.group_account_readonly")
        keeper = user("pan_f_keeper", "account.group_account_user")
        other = self.env["res.company"].create({"name": "Other"})
        stranger = new_test_user(
            self.env,
            login="pan_f_other",
            groups="account.group_account_manager",
            company_id=other.id,
            company_ids=[Command.set(other.ids)],
        )
        self.env.invalidate_all()
        for somebody in (employee, invoicing):
            for records in (budget, budget.item_ids, budget.pan_line_ids):
                with self.assertRaises(AccessError):
                    records.with_user(somebody).read(["display_name"])
        mine = budget.with_user(reader)
        self.assertEqual(mine.pan_line_ids.amount, 1200)
        with self.assertRaises(AccessError):
            mine.pan_line_ids.amount = 5
        with self.assertRaises(AccessError):
            mine.action_confirm()
        before = self.env
        self.env = self.env(user=reader)
        rows = self.compare(mine, "2024-01-01", "2024-01-31")
        self.assertAmounts(rows["expense"], [40, 100, -60, -0.6])
        self.assertTrue(self.instance.compute()["body"])
        mine.action_pan_export()
        self.env = before
        theirs = budget.with_user(keeper)
        theirs.pan_line_ids.month_1 = 7
        theirs.action_confirm()
        theirs.action_draft()
        self.load(theirs, ["Account", "Name", "Year"], [self.expense.code, "", 24])
        self.assertEqual(budget.pan_line_ids.amount, 24)
        with self.assertRaises(AccessError):
            budget.with_user(stranger).pan_line_ids.read(["amount"])

    # OCA's own way

    def test_items_of_oca(self):
        """An item that is not of one month, on a budget that is open already."""
        budget = self.budget()
        item = self.env["mis.budget.by.account.item"].create(
            {
                "budget_id": budget.id,
                "company_id": self.company.id,
                "account_id": self.expense.id,
                "date_from": "2024-01-01",
                "date_to": "2024-03-31",
                "balance": 91,
            }
        )
        line = item.pan_line_id
        self.assertEqual(self.months(line), [31, 29, 31] + [0] * 9)
        self.env.flush_all()
        self.env.cr.execute("UPDATE mis_budget_by_account_item SET pan_line_id = NULL")
        self.env.cr.execute("DELETE FROM pan_financial_budget_line")
        self.env.invalidate_all()
        budget.state = "confirmed"
        hooks.post_init_hook(self.env)
        self.assertEqual(budget.pan_line_ids.amount, 91)
        budget.action_draft()
        budget.pan_line_ids.month_2 = 9
        self.assertEqual(self.months(budget.pan_line_ids)[:4], [31, 9, 31, 0])
        self.assertEqual(len(budget.item_ids), 3)

    def test_one_menu(self):
        theirs = [
            self.env.ref(f"mis_builder_budget.{name}")
            for name in ("mis_budget_menu", "mis_budget_by_account_menu")
        ]
        self.assertFalse(any(menu.active for menu in theirs))
        self.env["res.company"]._pan_financial_budget_menu(ours=False)
        self.assertTrue(all(menu.active for menu in theirs))
