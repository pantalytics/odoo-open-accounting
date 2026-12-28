# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""Every figure is calculated from the list of entries of the test, in Decimal, with the
rates of the test. The list is not read from the books."""

import io
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from random import Random

import openpyxl
from freezegun import freeze_time

from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, new_test_user, tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

from ..wizards.pan_consolidation import Rates

# euros per dollar, from that day on
RATES = {
    "2024-01-01": "0.80",
    "2025-01-01": "0.90",
    "2025-03-10": "0.95",
    "2025-06-15": "0.85",
    "2025-09-01": "0.92",
    "2025-12-31": "1.10",
}
EQUITY = ("equity", "equity_unaffected")
RESULT = ("income", "expense")


def rate(day):
    return Decimal([r for d, r in sorted(RATES.items()) if d <= str(day)][-1])


def cent(amount):
    return Decimal(str(amount)).quantize(Decimal("0.01"), ROUND_HALF_UP)


@tagged("post_install", "-at_install")
@freeze_time("2026-01-15")
class TestConsolidation(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.eur, cls.usd = cls.env.ref("base.EUR"), cls.env.ref("base.USD")
        cls.eur.active = True
        cls.parent = cls.company_data["company"]  # dollars, its year ends on 30 June
        cls.parent.write({"fiscalyear_last_month": "6", "fiscalyear_last_day": 30})
        cls.branch = cls.env["res.company"].create(
            {"name": "Branch", "parent_id": cls.parent.id}
        )
        cls.other = cls.setup_other_company(name="Euro company")["company"]
        cls.other.currency_id = cls.eur
        companies = cls.parent + cls.branch + cls.other
        cls.env.user.company_ids |= companies
        cls.env = cls.env(
            context={**cls.env.context, "allowed_company_ids": companies.ids}
        )
        cls.env["res.currency.rate"].search([]).unlink()
        cls.env["res.currency.rate"].create(
            [
                {
                    "currency_id": cls.eur.id,
                    "name": day,
                    "rate": float(amount),
                    "company_id": cls.parent.id,
                }
                for day, amount in RATES.items()
            ]
        )
        cls.accounts = {}
        for company in cls.parent, cls.other:
            for number, kind in enumerate(
                (
                    "asset_cash",
                    "asset_current",
                    "asset_fixed",
                    "liability_current",
                    "equity",
                    "income",
                    "expense",
                )
            ):
                cls.accounts[company, kind] = (
                    cls.env["account.account"]
                    .with_company(company)
                    .create(
                        {
                            "name": kind,
                            "code": f"9999{number}",
                            "account_type": kind,
                            "company_ids": [Command.set(company.ids)],
                        }
                    )
                )

    def setUp(self):
        super().setUp()
        self.entries = []

    def book(self, company, day, amount, debit, credit, **vals):
        root = company.root_id
        move = (
            self.env["account.move"]
            .with_company(company)
            .create(
                {
                    "date": day,
                    "company_id": company.id,
                    "line_ids": [
                        Command.create(
                            {
                                "account_id": self.accounts[root, kind].id,
                                "balance": balance,
                                **vals,
                            }
                        )
                        for kind, balance in ((debit, amount), (credit, -amount))
                    ],
                }
            )
        )
        move.action_post()
        self.entries += [
            (company, day, debit, Decimal(str(amount))),
            (company, day, credit, -Decimal(str(amount))),
        ]
        return move

    def report(self, **vals):
        return self.env["pan.consolidation"].create(
            {
                "company_id": self.parent.id,
                "currency_id": self.usd.id,
                "company_ids": [Command.set((self.parent + self.other).ids)],
                "date_from": "2025-01-01",
                "date_to": "2025-12-31",
                **vals,
            }
        )

    def rows(self, report):
        """{name: {column: amount}}, checked for what is always true"""
        data = report._pan_data()
        rows = {
            row["name"]: {key: cent(a) for key, a in row["amounts"].items()}
            for part in data["reports"]
            for row in part["rows"]
        }
        keys = [key for key, _name in data["columns"]]
        for key in keys:
            self.assertEqual(
                rows["Total Assets"][key], rows["Total Liabilities and Equity"][key]
            )
            self.assertEqual(rows["Net Profit"][key], rows["Result of the Period"][key])
        for row in rows.values():
            self.assertEqual(sum(row[key] for key in keys[:-1]), row["all"])
        return rows

    def expected(self, companies, target, start, end, kinds, before=None):
        """Sum of the list, in the currency of the report, per account rounded"""
        sums = {}
        for company, day, kind, amount in self.entries:
            if company not in companies or kind not in kinds or day > end:
                continue
            if kind in RESULT and (day < start) != bool(before):
                continue
            on = day if kind in EQUITY + RESULT else end
            own = company.currency_id.name
            if own == "EUR" and target == "USD":
                amount /= rate(on)
            elif own == "USD" and target == "EUR":
                amount *= rate(on)
            key = company, kind
            sums[key] = sums.get(key, 0) + amount
        return sum(map(cent, sums.values()), Decimal(0))

    def difference(self, companies, target, end):
        """The translation difference by itself: each change of what is owned less owed,
        times the change of the rate since"""
        total = Decimal(0)
        for company, day, kind, amount in self.entries:
            if company in companies and kind not in EQUITY + RESULT and day <= end:
                if company.currency_id.name == "EUR" and target == "USD":
                    total += amount / rate(end) - amount / rate(day)
                elif company.currency_id.name == "USD" and target == "EUR":
                    total += amount * rate(end) - amount * rate(day)
        return total

    # ---------------------------------------------------------------------------------

    def test_by_hand(self):
        """One euro company: 900 of capital at 0.90, a sale of 95 at 0.95, closing at
        1.10. In dollars: 1000 and 100 become 904.55."""
        self.book(self.other, "2025-01-01", 900, "asset_cash", "equity")
        self.book(self.other, "2025-03-10", 95, "asset_cash", "income")
        rows = self.rows(self.report(company_ids=[Command.set(self.other.ids)]))
        for name, amount in (
            ("Revenue", "100"),
            ("Net Profit", "100"),
            ("Bank and Cash", "904.55"),
            ("Equity", "1000"),
            ("Results of Earlier Periods", "0"),
            ("Translation Difference", "-195.45"),
            ("Elimination Difference", "0"),
            ("Total Equity", "904.55"),
        ):
            self.assertEqual(rows[name]["all"], Decimal(amount), name)

    def test_random_books_in_both_currencies(self):
        random = Random(3)
        pairs = (
            ("asset_cash", "income"),
            ("expense", "asset_cash"),
            ("asset_fixed", "liability_current"),
            ("asset_cash", "equity"),
            ("expense", "liability_current"),
            ("liability_current", "asset_cash"),
        )
        companies = self.parent, self.branch, self.other
        for _i in range(90):
            day = date(
                random.choice((2024, 2025)),
                random.randint(1, 12),
                random.randint(1, 28),
            )
            self.book(
                random.choice(companies),
                str(day),
                random.randint(100, 99999) / 100,
                *random.choice(pairs),
            )
        groups = {self.parent: self.parent + self.branch, self.other: self.other}
        for target in "USD", "EUR":
            for start, end in (
                ("2025-01-01", "2025-12-31"),
                ("2024-07-01", "2025-06-30"),
            ):
                report = self.report(
                    currency_id=self.env.ref(f"base.{target}").id,
                    date_from=start,
                    date_to=end,
                )
                rows = self.rows(report)
                for company, family in groups.items():
                    for name, sign, kinds, before in (
                        ("Bank and Cash", 1, ("asset_cash",), None),
                        ("Fixed Assets", 1, ("asset_fixed",), None),
                        ("Other Current Liabilities", -1, ("liability_current",), None),
                        ("Equity", -1, ("equity",), None),
                        ("Revenue", -1, ("income",), None),
                        ("Operating Expenses", 1, ("expense",), None),
                        ("Results of Earlier Periods", -1, RESULT, True),
                    ):
                        self.assertEqual(
                            rows[name][company.id],
                            sign
                            * self.expected(family, target, start, end, kinds, before),
                            (target, end, company.name, name),
                        )
                    difference = self.difference(family, target, end)
                    self.assertAlmostEqual(
                        rows["Translation Difference"][company.id],
                        difference,
                        # a cent for each rounded account
                        delta=Decimal("0.05"),
                    )
                    if company.currency_id.name == target:
                        self.assertEqual(rows["Translation Difference"][company.id], 0)

    def test_periods_add_up(self):
        """A year is the sum of its months, and what was the result of a period is that
        amount in the equity of the next one."""
        for month, amount in ((1, 100), (3, 250), (7, 77.77), (12, 19)):
            self.book(self.other, f"2025-{month:02}-12", amount, "asset_cash", "income")
        half = self.rows(self.report(date_to="2025-06-30"))
        rest = self.rows(self.report(date_from="2025-07-01"))
        year = self.rows(self.report())
        self.assertAlmostEqual(
            half["Net Profit"]["all"] + rest["Net Profit"]["all"],
            year["Net Profit"]["all"],
            delta=Decimal("0.01"),
        )
        self.assertEqual(
            rest["Results of Earlier Periods"]["all"], half["Net Profit"]["all"]
        )
        # the year of the other company began on another day, for both it is this period
        self.assertEqual(year["Results of Earlier Periods"]["all"], 0)

    def test_result_moved_to_equity(self):
        """An entry between results and equity changes nothing in total"""
        self.book(self.other, "2024-05-01", 500, "asset_cash", "income")
        before = self.rows(self.report())
        self.book(self.other, "2025-03-10", 300, "income", "equity")
        after = self.rows(self.report())
        for name in "Total Equity", "Translation Difference":
            self.assertEqual(before[name], after[name])

    def invoice(self, company, partner, kind, day, amount, currency=None, tax=None):
        receivable = (
            self.env["account.account"]
            .with_company(company)
            .search(
                [
                    ("company_ids", "in", company.root_id.ids),
                    ("account_type", "=", "asset_receivable"),
                ],
                limit=1,
            )
        )
        payable = (
            self.env["account.account"]
            .with_company(company)
            .search(
                [
                    ("company_ids", "in", company.root_id.ids),
                    ("account_type", "=", "liability_payable"),
                ],
                limit=1,
            )
        )
        partner.with_company(company).write(
            {
                "property_account_receivable_id": receivable.id,
                "property_account_payable_id": payable.id,
            }
        )
        side = "income" if kind.startswith("out") else "expense"
        move = (
            self.env["account.move"]
            .with_company(company)
            .create(
                {
                    "move_type": kind,
                    "partner_id": partner.id,
                    "invoice_date": day,
                    "date": day,
                    "currency_id": (currency or company.currency_id).id,
                    "invoice_line_ids": [
                        Command.create(
                            {
                                "name": "x",
                                "price_unit": amount,
                                "account_id": self.accounts[company.root_id, side].id,
                                "tax_ids": [Command.set(tax.ids if tax else [])],
                            }
                        )
                    ],
                }
            )
        )
        move.action_post()
        return move

    def test_elimination_of_partners(self):
        """The euro company bills 95 euro on a day at 0.95, the parent books 100 dollars.
        VAT stays, and so does the customer outside the group."""
        tax = (
            self.env["account.tax"]
            .with_company(self.other)
            .search(
                [
                    ("company_id", "=", self.other.id),
                    ("type_tax_use", "=", "sale"),
                    ("amount", ">", 0),
                ],
                limit=1,
            )
        )
        vat = cent(95 * Decimal(str(tax.amount)) / 100)
        self.invoice(
            self.other, self.parent.partner_id, "out_invoice", "2025-03-10", 95, tax=tax
        )
        self.invoice(
            self.parent,
            self.other.partner_id,
            "in_invoice",
            "2025-03-10",
            float(cent(95 + vat)),
            self.eur,
        )
        self.invoice(self.other, self.partner_a, "out_invoice", "2025-03-10", 190)
        rows = self.rows(self.report())
        self.assertEqual(rows["Revenue"][self.other.id], 300)
        self.assertEqual(rows["Revenue"]["out"], -100)
        self.assertEqual(rows["Revenue"]["all"], 200)
        cost = cent((95 + vat) / Decimal("0.95"))
        self.assertEqual(rows["Operating Expenses"]["out"], -cost)
        self.assertEqual(rows["Operating Expenses"]["all"], 0)
        self.assertEqual(rows["Receivables"]["all"], cent(190 / rate("2025-12-31")))
        self.assertEqual(rows["Payables"]["all"], 0)
        self.assertEqual(
            rows["Other Current Liabilities"]["all"], cent(vat / rate("2025-12-31"))
        )
        # The parent has not valued its debt at the closing rate, and has the VAT as a cost
        owed = cent((95 + vat) / rate("2025-12-31"))
        self.assertEqual(rows["Receivables"]["out"], -owed)
        self.assertEqual(rows["Payables"]["out"], -cost)
        self.assertEqual(
            rows["Elimination Difference"]["out"],
            -owed + cost + 100 - cost,
        )
        # not eliminated
        rows = self.rows(self.report(eliminate_partners=False))
        self.assertEqual(rows["Revenue"]["all"], 300)
        self.assertEqual(set(rows["Elimination Difference"].values()), {0})

    def test_realized_difference_between_companies(self):
        """What the parent lost on the rate is a loss of the group too"""
        bill = self.invoice(
            self.parent, self.other.partner_id, "in_invoice", "2025-03-10", 95, self.eur
        )
        item = bill.line_ids.filtered(lambda i: i.account_type == "liability_payable")
        payment = self.env["account.move"].create(
            {
                "date": "2025-06-15",
                "line_ids": [
                    Command.create(
                        {
                            "account_id": account,
                            "currency_id": self.eur.id,
                            "amount_currency": amount,
                            "partner_id": self.other.partner_id.id,
                        }
                    )
                    for account, amount in (
                        (item.account_id.id, 95),
                        (self.accounts[self.parent, "asset_cash"].id, -95),
                    )
                ],
            }
        )
        payment.action_post()
        (
            item + payment.line_ids.filtered(lambda i: i.account_id == item.account_id)
        ).reconcile()
        rows = self.rows(self.report())
        paid = cent(Decimal(95) / rate("2025-06-15"))
        self.assertEqual(rows["Bank and Cash"]["all"], -paid)
        self.assertEqual(rows["Net Profit"][self.parent.id], -paid)
        # the bill is out, the difference is not
        self.assertEqual(rows["Net Profit"]["all"], 100 - paid)

    def test_debt_at_closing_rate(self):
        """With the revaluation of the other module, both sides are equal"""
        if "pan.revaluation" not in self.env:
            self.skipTest("pan_accounting_currency_revaluation is not installed")
        self.invoice(
            self.other, self.parent.partner_id, "out_invoice", "2025-03-10", 95
        )
        self.invoice(
            self.parent, self.other.partner_id, "in_invoice", "2025-03-10", 95, self.eur
        )
        report = self.env["pan.revaluation"].with_company(self.parent)
        report.create(
            {"date": "2025-12-31", "company_id": self.parent.id}
        ).action_book()
        rows = self.rows(self.report())
        self.assertEqual(
            rows["Payables"][self.parent.id], cent(95 / rate("2025-12-31"))
        )
        for name in "Payables", "Receivables", "Elimination Difference":
            self.assertEqual(rows[name]["all"], 0)
        self.assertEqual(rows["Net Profit"]["all"], 100 - cent(95 / rate("2025-12-31")))

    def test_elimination_of_accounts(self):
        """A participation of 1000 dollars and the capital of 900 euro it paid for"""
        self.book(self.parent, "2025-01-01", 1000, "asset_current", "asset_cash")
        self.book(self.other, "2025-01-01", 900, "asset_cash", "equity")
        self.accounts[self.parent, "asset_current"].pan_eliminate = True
        self.accounts[self.other, "equity"].pan_eliminate = True
        rows = self.rows(self.report())
        self.assertEqual(rows["Equity"]["all"], 0)
        self.assertEqual(rows["Other Current Assets"]["all"], 0)
        self.assertEqual(rows["Elimination Difference"]["all"], 0)
        self.assertEqual(
            rows["Translation Difference"]["all"], cent(900 / rate("2025-12-31")) - 1000
        )

    def test_columns_and_companies(self):
        self.book(self.parent, "2025-03-10", 10, "asset_cash", "income")
        self.book(self.branch, "2025-03-10", 5, "asset_cash", "income")
        rows = self.rows(self.report())
        self.assertEqual(rows["Revenue"][self.parent.id], 15)
        chosen = (self.parent + self.branch).ids
        rows = self.rows(self.report(company_ids=[Command.set(chosen)]))
        self.assertEqual(rows["Revenue"][self.parent.id], 10)
        self.assertEqual(rows["Revenue"][self.branch.id], 5)
        self.assertEqual(rows["Revenue"]["all"], 15)
        # not in silence without a branch that the user may not see
        user = new_test_user(
            self.env,
            "consolidation_no_branch",
            "account.group_account_user",
            company_id=self.parent.id,
            company_ids=[Command.set((self.parent + self.other).ids)],
        )
        report = (
            self.env["pan.consolidation"]
            .with_user(user)
            .with_context(allowed_company_ids=(self.parent + self.other).ids)
            .create({"company_ids": [Command.set(self.parent.ids)]})
        )
        with self.assertRaisesRegex(UserError, "no access to Branch"):
            report._pan_data()
        self.assertIn("no access to Branch", report.html)

    def test_companies_that_are_not_ticked(self):
        """The company menu says where you work, not what the group is. The figures are
        those of all companies ticked."""
        self.book(self.parent, "2025-03-10", 10, "asset_cash", "income")
        self.book(self.branch, "2025-03-10", 5, "asset_cash", "income")
        self.book(self.other, "2025-03-10", 95, "asset_cash", "income")
        ticked = self.rows(self.report())
        one = self.env["pan.consolidation"].with_context(
            allowed_company_ids=self.parent.ids
        )
        # opened with one company ticked: all of the user are in it
        action = one.action_open()
        report = one.browse(action["res_id"])
        self.env.invalidate_all()
        self.assertLessEqual(
            {self.parent.id, self.other.id},
            {key for key, _name in report._pan_data()["columns"]},
        )
        self.assertNotIn(
            self.branch.id, [key for key, _name in report._pan_data()["columns"]]
        )
        # and on the screen, though the browser keeps sending the ticked one
        spec = {"company_ids": {"fields": {"display_name": {}}}}
        for shown in (report.web_read(spec), report.web_save({}, spec)):
            self.env.invalidate_all()
            self.assertLessEqual(
                {self.parent.id, self.other.id},
                {company["id"] for company in shown[0]["company_ids"]},
            )
        companies = one.env["res.company"].with_context(pan_every_company=True)
        named = {"display_name": {}}
        self.assertIn(
            self.other.id, [c["id"] for c in companies.web_name_search("", named)]
        )
        found = companies.web_search_read([], named)["records"]
        self.assertIn(self.other.id, [c["id"] for c in found])
        # what is chosen is what counts, and no amount changes
        report = self.report().with_env(one.env)
        self.env.invalidate_all()
        self.assertEqual(self.rows(report), ticked)
        self.env.invalidate_all()
        self.assertIn("100.00", report.html)
        self.env.invalidate_all()
        action = report.action_accounts()
        lines = report.env["pan.consolidation.line"].search(action["domain"])
        self.assertEqual(lines.company_id, self.parent + self.branch + self.other)
        line = lines.filtered(lambda i: i.company_id == self.other)[:1]
        with self.assertRaisesRegex(UserError, self.other.name):
            line.with_env(one.env).action_items()
        line = lines.filtered(lambda i: i.company_id == self.parent)[:1]
        action = line.with_env(one.env).action_items()
        self.assertTrue(one.env["account.move.line"].search(action["domain"]))
        # two that are ticked are the choice of the user
        two = one.with_context(allowed_company_ids=(self.parent + self.other).ids)
        action = two.action_open()
        report = two.browse(action["res_id"])
        self.assertEqual(report.company_ids, self.parent + self.other)

    def test_rates_are_those_of_odoo(self):
        self.env["res.currency.rate"].create(
            [
                {
                    "currency_id": self.env.ref(f"base.{name}").id,
                    "name": day,
                    "rate": amount,
                    "company_id": company,
                }
                for name, day, amount, company in (
                    ("GBP", "2025-04-01", 0.7, False),
                    ("GBP", "2025-08-01", 0.6, self.parent.id),
                    ("USD", "2025-05-01", 1.02, False),
                )
            ]
        )
        gbp = self.env.ref("base.GBP")
        for target in self.usd, self.eur, gbp:
            rates = Rates(self.env, self.branch, target)
            for currency in self.usd, self.eur, gbp:
                for month in range(1, 13):
                    day = date(2025, month, 7)
                    self.assertAlmostEqual(
                        rates.get(currency, day),
                        self.env["res.currency"]._get_conversion_rate(
                            currency, target, self.parent, day
                        ),
                        10,
                    )

    def test_no_rate(self):
        self.env.ref("base.GBP").active = True
        report = self.report(currency_id=self.env.ref("base.GBP").id)
        with self.assertRaisesRegex(UserError, "no rate of GBP"):
            report._pan_data()

    def test_draft_and_other_periods_do_not_count(self):
        self.book(self.parent, "2026-01-01", 10, "asset_cash", "income")
        self.book(self.parent, "2025-05-01", 7, "asset_cash", "income").button_draft()
        self.assertEqual(
            {a for row in self.rows(self.report()).values() for a in row.values()}, {0}
        )

    def test_screen_accounts_and_files(self):
        self.book(self.other, "2024-05-01", 80, "asset_cash", "income")
        move = self.book(self.other, "2025-03-10", 95, "asset_cash", "income")
        action = self.env["pan.consolidation"].action_open()
        with Form(self.env["pan.consolidation"].browse(action["res_id"])) as form:
            form.date_from, form.date_to = "2025-01-01", "2025-12-31"
            self.assertIn("100.00", form.html)
        report = form.record
        lines = self.env["pan.consolidation.line"].search(
            report.action_accounts()["domain"]
        )
        self.assertAlmostEqual(
            sum(lines.filtered(lambda i: i.kind == "income").mapped("amount")), -200
        )
        line = lines.filtered(lambda i: i.kind == "income" and not i.earlier)
        self.assertEqual((line.balance, line.amount), (-95, -100))
        items = self.env["account.move.line"].search(line.action_items()["domain"])
        self.assertEqual(
            items, move.line_ids.filtered(lambda i: i.account_type == "income")
        )
        html = (
            self.env["ir.actions.report"]
            ._render_qweb_html(
                "pan_accounting_consolidation.report_consolidation", report.ids
            )[0]
            .decode()
        )
        self.assertIn("Translation Difference", html)
        export = report.action_export()
        content = self.env["ir.actions.report"]._render_xlsx(
            export["report_name"], report.ids, {}
        )[0]
        book = openpyxl.load_workbook(io.BytesIO(content))
        self.assertIn(100, [cell.value for row in book.worksheets[0] for cell in row])
        self.assertEqual(len(book.worksheets), 2)

    def test_roles(self):
        self.book(self.other, "2025-03-10", 95, "asset_cash", "income")
        Report = self.env["pan.consolidation"]
        both = (self.parent + self.branch + self.other).ids
        for group, companies, allowed in (
            ("readonly", both, True),
            ("user", both, True),
            ("invoice", both, False),
            ("manager", self.parent.ids, None),
        ):
            user = new_test_user(
                self.env,
                f"consolidation_{group}",
                f"account.group_account_{group}",
                company_id=self.parent.id,
                company_ids=[Command.set(companies)],
            )
            mine = Report.with_user(user).with_context(allowed_company_ids=companies)
            vals = {"date_from": "2025-01-01", "date_to": "2025-12-31"}
            if allowed is False:
                with self.assertRaises(AccessError):
                    mine.create(vals)
                continue
            if allowed:
                self.assertIn("100.00", mine.create(vals).html)
                continue
            # A company that is not theirs
            with self.assertRaises(UserError):
                mine.create(
                    {**vals, "company_ids": [Command.set(self.other.ids)]}
                )._pan_data()
