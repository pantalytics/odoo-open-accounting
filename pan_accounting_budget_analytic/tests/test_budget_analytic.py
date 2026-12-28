# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""What is achieved is added up here from what was typed in, in cents, not from the
analytic items the module reads."""

import random
from datetime import date

from freezegun import freeze_time

from odoo import Command
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import Form, new_test_user, tagged
from odoo.tools import SQL

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

from .. import hooks


class BudgetCommon(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        cls.expense = cls.company_data["default_account_expense"]
        cls.revenue = cls.company_data["default_account_revenue"]
        cls.bank = cls.company_data["default_journal_bank"].default_account_id
        names = ("Budget projects", "Budget departments", "Empty")
        cls.projects, cls.departments, cls.empty = cls.env[
            "account.analytic.plan"
        ].create([{"name": name} for name in names])
        cls.a, cls.b = cls.analytic(cls.projects, "A"), cls.analytic(cls.projects, "B")
        cls.sales = cls.analytic(cls.departments, "Sales")
        cls.shop = cls.analytic(cls.departments, "Shop")
        cls.foreign = cls.setup_other_currency(
            "GBP", rates=[("2020-01-01", 2.0), ("2024-07-01", 4.0)]
        )
        cls.col_p = cls.projects._column_name()
        cls.col_d = cls.departments._column_name()

    @classmethod
    def analytic(cls, plan, name, company=False):
        return cls.env["account.analytic.account"].create(
            {"name": name, "plan_id": plan.id, "company_id": company and company.id}
        )

    def budget(self, lines, start="2024-01-01", end="2024-12-31", state="open", **vals):
        """lines: (values of the plans, amount)"""
        budget = self.env["crossovered.budget"].create(
            {
                "name": "Budget",
                "budget_type": "expense",
                "date_from": start,
                "date_to": end,
                "company_id": self.company.id,
                "crossovered_budget_line_ids": [
                    Command.create(
                        {
                            "date_from": start,
                            "date_to": end,
                            "planned_amount": amount,
                            **values,
                        }
                    )
                    for values, amount in lines
                ],
                **vals,
            }
        )
        if state == "open":
            budget.action_budget_confirm()
        return budget

    def entry(self, amount, distribution, day="2024-03-01", account=None, **vals):
        """Costs of this amount; a negative amount takes them back."""
        move = self.env["account.move"].create(
            {
                "date": day,
                "company_id": self.company.id,
                "line_ids": [
                    Command.create(
                        {
                            "account_id": (account or self.expense).id,
                            "balance": amount,
                            "analytic_distribution": distribution,
                        }
                    ),
                    Command.create({"account_id": self.bank.id, "balance": -amount}),
                ],
                **vals,
            }
        )
        move.action_post()
        return move

    def key(self, *accounts):
        return ",".join(str(account.id) for account in accounts)

    def achieved(self, budget):
        budget.invalidate_recordset()
        budget.crossovered_budget_line_ids.invalidate_recordset()
        return [
            round(x, 2)
            for x in budget.crossovered_budget_line_ids.mapped("practical_amount")
        ]


@tagged("post_install", "-at_install")
class TestBudgetAnalytic(BudgetCommon):
    def test_random_books(self):
        """Bills, invoices and their credit notes, in two currencies, on one plan, on two
        plans in one share or in two, in parts, in and out of the period, draft or posted."""
        rng = random.Random(19)
        lines = [
            ({self.col_p: self.a.id}, 1),
            ({self.col_p: self.b.id}, 1),
            ({self.col_d: self.sales.id}, 1),
            ({self.col_p: self.a.id, self.col_d: self.sales.id}, 1),
            ({self.col_p: self.b.id, self.col_d: self.shop.id}, 1),
        ]
        wanted = [
            {a for a in (self.a, self.b, self.sales, self.shop) if a.id in v.values()}
            for v, _amount in lines
        ]
        period = (date(2024, 2, 1), date(2024, 9, 30))
        totals = {kind: [0] * len(lines) for kind in ("expense", "revenue", "both")}
        for _ in range(60):
            move_type = rng.choice(
                ("in_invoice", "in_refund", "out_invoice", "out_refund")
            )
            day = date(2024, rng.randint(1, 12), rng.choice((1, 15, 28)))
            posted = rng.random() < 0.8
            foreign = rng.random() < 0.4
            shares = rng.choice(
                (
                    [((self.a,), 100)],
                    [((self.a,), 25), ((self.b,), 75)],
                    [((self.b,), 50)],
                    [((self.a, self.sales), 50), ((self.b, self.shop), 50)],
                    [((self.a,), 100), ((self.sales,), 100)],
                    [((self.a, self.sales), 20), ((self.a, self.shop), 30)],
                )
            )
            amount = rng.randint(1, 500) * 4
            rate = (4 if day >= date(2024, 7, 1) else 2) if foreign else 1
            move = self.env["account.move"].create(
                {
                    "move_type": move_type,
                    "company_id": self.company.id,
                    "partner_id": self.partner_a.id,
                    "invoice_date": day,
                    "date": day,
                    "currency_id": (
                        self.foreign if foreign else self.company.currency_id
                    ).id,
                    "invoice_line_ids": [
                        Command.create(
                            {
                                "name": "x",
                                "price_unit": amount * rate,
                                "tax_ids": [],
                                "analytic_distribution": {
                                    self.key(*accounts): share
                                    for accounts, share in shares
                                },
                            }
                        )
                    ],
                }
            )
            if posted:
                move.action_post()
            if not posted or not period[0] <= day <= period[1]:
                continue
            kind = "expense" if move_type.startswith("in") else "revenue"
            sign = -1 if move_type.endswith("refund") else 1
            for i, accounts in enumerate(wanted):
                for found, share in shares:
                    if accounts <= set(found):
                        cents = sign * amount * share  # amount x 100 x share / 100
                        totals[kind][i] += cents
                        totals["both"][i] += cents if kind == "revenue" else -cents
        for kind, cents in totals.items():
            self.assertTrue(any(cents))
            budget = self.budget(lines, *map(str, period), budget_type=kind)
            self.assertEqual(self.achieved(budget), [c / 100 for c in cents], kind)
            report = self.env["pan.budget.report"].search(
                [("budget_id", "=", budget.id), ("source", "=", "achieved")]
            )
            self.assertAlmostEqual(sum(report.mapped("achieved")), sum(cents) / 100)
            line = budget.crossovered_budget_line_ids[0]
            action = line.action_pan_details()
            rows = self.env[action["res_model"]].search(action["domain"])
            self.assertAlmostEqual(sum(rows.mapped("achieved")), cents[0] / 100)
            self.assertAlmostEqual(sum(rows.mapped("budgeted")), 1)

    def test_changes_afterwards(self):
        budget = self.budget([({self.col_p: self.a.id}, 1000)])
        move = self.entry(300, {self.key(self.a): 100})
        self.assertEqual(self.achieved(budget), [300])
        cost = move.line_ids.filtered("analytic_distribution")
        cost.analytic_distribution = {self.key(self.a): 40, self.key(self.b): 60}
        self.assertEqual(self.achieved(budget), [120])
        reversal = move._reverse_moves([{"date": "2024-04-01"}])
        self.assertEqual(self.achieved(budget), [120])
        reversal.action_post()
        self.assertEqual(self.achieved(budget), [0])
        reversal.button_draft()
        self.assertEqual(self.achieved(budget), [120])
        move.button_draft()
        self.assertEqual(self.achieved(budget), [0])

    def test_journal_items_only(self):
        """Hours, and what is typed on an analytic account by hand, are no journal items. An
        asset is no cost yet; a budgetary position decides otherwise."""
        budget = self.budget([({self.col_p: self.a.id}, 1000)])
        self.env["account.analytic.line"].create(
            {
                "name": "Hours",
                "amount": -80,
                "date": "2024-03-01",
                self.col_p: self.a.id,
                "company_id": self.company.id,
            }
        )
        asset = self.company_data["default_account_assets"].copy()
        self.entry(500, {self.key(self.a): 100}, account=asset)
        self.assertEqual(self.achieved(budget), [0])
        position = self.env["account.budget.post"].create(
            {
                "name": "Investments",
                "company_id": self.company.id,
                "account_ids": [Command.set(asset.ids)],
            }
        )
        invest = self.budget(
            [({self.col_p: self.a.id, "general_budget_id": position.id}, 1000)]
        )
        self.assertEqual(self.achieved(invest), [500])

    def test_days_of_the_period(self):
        budget = self.budget([({self.col_p: self.a.id}, 1)], "2024-03-01", "2024-03-31")
        for day, amount in (
            ("2024-02-29", 1),
            ("2024-03-01", 10),
            ("2024-03-31", 100),
            ("2024-04-01", 1000),
        ):
            self.entry(amount, {self.key(self.a): 100}, day=day)
        self.assertEqual(self.achieved(budget), [110])

    def test_companies(self):
        """The books of a company hold those of its branch, not those of another company."""
        branch = self.env["res.company"].create(
            {"name": "Branch", "parent_id": self.company.id}
        )
        other = self.setup_other_company()["company"]
        self.env.user.company_ids |= branch
        self.env = self.env(
            context={"allowed_company_ids": (self.company | branch | other).ids}
        )
        dist = {self.key(self.a): 100}
        self.entry(100, dist)
        journal = self.env["account.journal"].search(
            [("company_id", "=", self.company.id), ("type", "=", "general")], limit=1
        )
        self.entry(20, dist, company_id=branch.id, journal_id=journal.id)
        theirs = self.env["account.account"].search(
            [("company_ids", "in", other.id), ("account_type", "=", "expense")], limit=1
        )
        move = self.env["account.move"].create(
            {
                "date": "2024-03-01",
                "company_id": other.id,
                "journal_id": self.env["account.journal"]
                .search(
                    [("company_id", "=", other.id), ("type", "=", "general")], limit=1
                )
                .id,
                "line_ids": [
                    Command.create(
                        {
                            "account_id": theirs.id,
                            "balance": 7,
                            "analytic_distribution": dist,
                        }
                    ),
                    Command.create({"account_id": theirs.id, "balance": -7}),
                ],
            }
        )
        move.action_post()
        line = [({self.col_p: self.a.id}, 1)]
        budgets = [
            self.budget(line, company_id=company.id)
            for company in (self.company, branch, other)
        ]
        self.assertEqual([self.achieved(b)[0] for b in budgets], [120, 20, 7])
        user = new_test_user(
            self.env,
            login="pan_budget_other",
            groups="account.group_account_user",
            company_id=other.id,
            company_ids=[Command.set(other.ids)],
        )
        report = self.env["pan.budget.report"].with_user(user)
        report = report.with_context(allowed_company_ids=other.ids)
        self.assertEqual(report.search([]).budget_id, budgets[2].with_user(user))

    def test_theoretical(self):
        """Today is over as well: on the last day all of it."""
        budget = self.budget([({self.col_p: self.a.id}, 366)])
        line = budget.crossovered_budget_line_ids
        for day, amount in (
            ("2023-12-31", 0),
            ("2024-01-01", 1),
            ("2024-01-31", 31),
            ("2024-12-31", 366),
            ("2025-02-01", 366),
        ):
            with freeze_time(day):
                line.invalidate_recordset()
                self.assertAlmostEqual(line.theoretical_amount, amount)
                self.assertAlmostEqual(line.theoretical_percentage, amount / 366)

    def test_percentages(self):
        budget = self.budget(
            [({self.col_p: self.a.id}, 200), ({self.col_p: self.b.id}, 0)]
        )
        self.entry(50, {self.key(self.a): 100})
        self.achieved(budget)
        first, second = budget.crossovered_budget_line_ids
        self.assertEqual(first.achieved_percentage, 0.25)
        self.assertFalse(first.over_budget)
        self.assertEqual(second.achieved_percentage, 0)
        self.entry(150.01, {self.key(self.a): 100})
        self.achieved(budget)
        self.assertTrue(first.over_budget)

    def test_revise(self):
        budget = self.budget([({self.col_p: self.a.id}, 1000)], name="Costs")
        action = budget.action_pan_revise()
        second = self.env["crossovered.budget"].browse(action["res_id"])
        self.assertEqual(budget.action_pan_revise()["res_id"], second.id)
        self.assertEqual((second.state, budget.state), ("draft", "confirm"))
        second.crossovered_budget_line_ids.planned_amount = 1500
        second.action_budget_confirm()
        self.assertEqual((second.state, budget.state), ("confirm", "revised"))
        self.assertEqual((second.name, budget.name), ("Costs Rev 1", "Costs"))
        self.assertEqual(budget.crossovered_budget_line_ids.planned_amount, 1000)
        with self.assertRaises(UserError):
            budget.action_budget_draft()
        self.assertEqual(budget.action_pan_revise()["res_id"], second.id)
        second.action_budget_draft()
        second.action_budget_confirm()
        self.assertEqual(second.name, "Costs Rev 1")
        third = self.env["crossovered.budget"].browse(
            second.action_pan_revise()["res_id"]
        )
        third.action_budget_confirm()
        self.assertEqual(third.name, "Costs Rev 2")
        for version in (budget, second, third):
            found = self.env["crossovered.budget"].search(
                version.action_pan_versions()["domain"]
            )
            self.assertEqual(found, budget | second | third)
            self.assertEqual(version.pan_version_count, 3)
        third.action_budget_cancel()
        second.action_budget_draft()
        second.action_budget_confirm()
        self.assertEqual((budget.state, second.state), ("revised", "confirm"))
        self.assertFalse(second.copy().pan_revised_id)
        other = self.setup_other_company(name="Other")["company"]
        with self.assertRaises(UserError):
            second.copy({"company_id": other.id, "pan_revised_id": budget.id})

    def test_only_in_draft(self):
        budget = self.budget([({self.col_p: self.a.id}, 1000)])
        line = budget.crossovered_budget_line_ids
        for change in (
            lambda: line.write({"planned_amount": 1}),
            lambda: line.write({self.col_p: self.b.id}),
            lambda: line.unlink(),
            lambda: line.copy(),
            lambda: budget.write({"date_to": "2025-01-31"}),
            lambda: budget.write({"budget_type": "both"}),
            lambda: budget.unlink(),
        ):
            with self.assertRaises(UserError), self.cr.savepoint():
                change()
        budget.write({"date_to": "2024-12-31", "name": "Other name"})
        budget.action_budget_draft()
        line.planned_amount = 5
        budget.action_budget_confirm()
        budget.action_budget_cancel()
        budget.unlink()
        self.assertFalse(line.exists())

    def test_turned_around(self):
        with self.assertRaisesRegex(ValidationError, "after its end date"):
            self.budget(
                [({self.col_p: self.a.id}, 1)],
                "2024-12-31",
                "2024-01-01",
                state="draft",
            )
        budget = self.budget([({self.col_p: self.a.id}, 1)], state="draft")
        with self.assertRaisesRegex(ValidationError, "after its end date"):
            budget.date_to = "2023-12-31"

    def test_period_of_the_lines(self):
        """Lines go along with the period of their budget, unless they have their own."""
        budget = self.budget(
            [({self.col_p: self.a.id}, 1), ({self.col_p: self.b.id}, 1)], state="draft"
        )
        own, line = budget.crossovered_budget_line_ids
        own.write({"date_from": "2024-02-01", "date_to": "2024-02-29"})
        budget.write({"date_from": "2023-07-01", "date_to": "2024-06-30"})
        self.assertEqual(line.date_from, date(2023, 7, 1))
        self.assertEqual(line.date_to, date(2024, 6, 30))
        self.assertEqual(own.date_to, date(2024, 2, 29))
        with Form(budget) as form:
            form.date_to = "2024-07-31"
        self.assertEqual(line.date_to, date(2024, 7, 31))
        self.assertEqual(own.date_to, date(2024, 2, 29))

    def test_screen(self):
        context = {"default_budget_type": "expense"}
        with Form(self.env["crossovered.budget"].with_context(**context)) as form:
            form.name = "By hand"
            form.date_from = "2024-01-01"
            form.date_to = "2024-06-30"
            with form.crossovered_budget_line_ids.new() as line:
                line[self.col_p] = self.a
                line[self.col_d] = self.sales
                line.planned_amount = 10
        line = form.record.crossovered_budget_line_ids
        self.assertEqual(form.record.budget_type, "expense")
        self.assertEqual(line.date_to, date(2024, 6, 30))
        self.assertEqual(line.analytic_account_id, self.a)
        self.assertEqual(line.display_name, "By hand - A and Sales")
        with self.assertRaises(ValidationError):
            self.budget([({}, 1)])
        with self.assertRaises(ValidationError):
            line.write({self.col_p: False, self.col_d: False})

    def test_budget_of_before(self):
        """A budget of the OCA: a budgetary position, one analytic account, costs below
        zero, no type. It keeps its amounts, and gets its account in the right column."""
        position = self.env["account.budget.post"].create(
            {
                "name": "Costs",
                "company_id": self.company.id,
                "account_ids": [Command.set(self.expense.ids)],
            }
        )
        budget = self.env["crossovered.budget"].create(
            {
                "name": "Before",
                "date_from": "2024-01-01",
                "date_to": "2024-12-31",
                "company_id": self.company.id,
                "crossovered_budget_line_ids": [
                    Command.create(
                        {
                            "general_budget_id": position.id,
                            "analytic_account_id": account and account.id,
                            "date_from": "2024-01-01",
                            "date_to": "2024-12-31",
                            "planned_amount": -1000,
                        }
                    )
                    for account in (self.sales, False)
                ],
            }
        )
        line = budget.crossovered_budget_line_ids[0]
        self.assertEqual(budget.budget_type, "both")
        self.entry(300, {self.key(self.sales): 100})
        self.entry(44, {self.key(self.shop): 100})
        self.assertEqual(self.achieved(budget), [-300, -344])
        self.env.flush_all()
        self.env.cr.execute(
            f"UPDATE crossovered_budget_lines SET {self.col_d} = NULL WHERE id = %s",
            [line.id],
        )
        self.env.invalidate_all()
        self.assertFalse(line[self.col_d])
        hooks.post_init_hook(self.env)
        self.assertEqual(line[self.col_d], self.sales)
        self.assertEqual(line.analytic_account_id, self.sales)
        line.analytic_account_id = self.a
        self.assertEqual((line[self.col_p], bool(line[self.col_d])), (self.a, False))
        budget.action_budget_confirm()
        budget.action_budget_validate()
        budget.action_budget_done()
        budget.action_budget_draft()

    def test_account_to_another_plan(self):
        budget = self.budget([({self.col_p: self.a.id}, 1000)])
        self.entry(300, {self.key(self.a): 100})
        self.a.plan_id = self.departments
        line = budget.crossovered_budget_line_ids
        line.invalidate_recordset()
        self.assertEqual((bool(line[self.col_p]), line[self.col_d]), (False, self.a))
        self.assertEqual(self.achieved(budget), [300])
        both = self.budget([({self.col_p: self.b.id, self.col_d: self.sales.id}, 1)])
        with self.assertRaises(UserError):
            self.b.plan_id = self.departments
        self.assertTrue(both)

    def test_generate(self):
        def split(**vals):
            wizard = self.env["pan.budget.generate"].create(
                {"company_id": self.company.id, "plan_ids": self.projects.ids, **vals}
            )
            action = wizard.action_split()
            return self.env["crossovered.budget"].search(
                action["domain"], order="date_from"
            )

        months = split(date_from="2025-07-01", date_to="2026-06-30", period="month")
        self.assertEqual(len(months), 12)
        self.assertEqual(months[0].name, "Budget July 2025")
        self.assertEqual(months[7].date_to, date(2026, 2, 28))
        self.assertEqual(set(months.mapped("state")), {"draft"})
        for budget in months:
            lines = budget.crossovered_budget_line_ids
            self.assertEqual(lines[self.col_p], self.a | self.b)
            self.assertEqual(set(lines.mapped("date_to")), {budget.date_to})
        quarters = split(
            date_from="2025-01-31",
            date_to="2025-12-31",
            period="quarter",
            plan_ids=(self.projects | self.departments).ids,
        )
        self.assertEqual(
            [(b.date_from, b.date_to) for b in quarters],
            [
                (date(2025, 1, 31), date(2025, 4, 29)),
                (date(2025, 4, 30), date(2025, 7, 30)),
                (date(2025, 7, 31), date(2025, 10, 30)),
                (date(2025, 10, 31), date(2025, 12, 31)),
            ],
        )
        self.assertEqual(
            {
                (line[self.col_p], line[self.col_d])
                for line in quarters[0].crossovered_budget_line_ids
            },
            {(p, d) for p in (self.a, self.b) for d in (self.sales, self.shop)},
        )
        years = split(date_from="2025-07-01", date_to="2027-06-30", period="year")
        self.assertEqual(
            years.mapped("date_to"), [date(2026, 6, 30), date(2027, 6, 30)]
        )
        years.unlink()
        with self.assertRaises(UserError):
            split(date_from="2025-01-01", date_to="2025-12-31", plan_ids=self.empty.ids)
        with self.assertRaises(UserError):
            split(date_from="2025-01-01", date_to="2024-12-31")
        with self.assertRaises(UserError):
            split(date_from="1000-01-01", date_to="2024-12-31")

    def test_no_analytic_accounts_for_every_employee(self):
        """With them go the hours of all colleagues."""
        analytic = "analytic.group_analytic_accounting"
        for group, given in (
            ("base.group_user", False),
            ("account.group_account_invoice", True),
            ("account.group_account_readonly", True),
        ):
            with self.subTest(group):
                implied = self.env.ref(group).all_implied_ids
                self.assertEqual(self.env.ref(analytic) in implied, given)

    def test_roles(self):
        budget = self.budget([({self.col_p: self.a.id}, 1000)], state="draft")
        self.entry(300, {self.key(self.a): 100})
        users = {
            name: new_test_user(
                self.env,
                login=f"pan_budget_{name}",
                groups=f"account.group_account_{name}",
                company_id=self.company.id,
                company_ids=[Command.set(self.company.ids)],
            )
            for name in ("invoice", "readonly", "user", "manager")
        }
        with self.assertRaises(AccessError):
            self.env["pan.budget.report"].with_user(users["invoice"]).search([])
        look = budget.with_user(users["readonly"])
        self.assertEqual(look.crossovered_budget_line_ids.practical_amount, 300)
        look.crossovered_budget_line_ids.action_pan_details()
        with self.assertRaises(AccessError):
            look.action_budget_confirm()
        with self.assertRaises(AccessError):
            self.env["pan.budget.generate"].with_user(users["readonly"]).create({})
        for name in ("user", "manager"):
            mine = budget.with_user(users[name])
            mine.action_budget_confirm()
            mine.action_pan_revise()
            mine.pan_revision_ids.unlink()
            mine.action_budget_draft()

    def test_export(self):
        budget = self.budget([({self.col_p: self.a.id}, 1000)])
        url = budget.action_budget_report_xlsx()["url"]
        for name in (self.col_p, self.col_d, "committed_amount"):
            self.assertIn(f"crossovered_budget_line_ids/{name}", url)

    def test_install_over_open_budgets(self):
        """Lines of before the module, of a budget that is open already."""
        budget = self.budget(
            [({self.col_p: self.a.id}, 5), ({self.col_d: self.sales.id}, 6)]
        )
        lines = budget.crossovered_budget_line_ids
        self.env.flush_all()
        self.env.cr.execute(
            SQL(
                "UPDATE crossovered_budget_lines SET %s = NULL, %s = NULL WHERE id = ANY(%s)",
                SQL.identifier(self.col_p),
                SQL.identifier(self.col_d),
                lines.ids,
            )
        )
        self.env.invalidate_all()
        hooks.post_init_hook(self.env)
        self.assertEqual(lines.mapped(self.col_p), self.a)
        self.assertEqual(lines.mapped(self.col_d), self.sales)

    def test_one_menu(self):
        theirs = self.env.ref("account_budget_oca.menu_act_crossovered_budget_view")
        self.assertFalse(theirs.active)
        self.env["res.company"]._pan_budget_menu(ours=False)
        self.assertTrue(theirs.active)


@tagged("post_install", "-at_install")
class TestPlanGoes(BudgetCommon):
    def test_plan_goes(self):
        plan = self.empty
        column = plan._column_name()
        self.assertIn(column, self.env["crossovered.budget.lines"]._fields)
        self.assertIn(column, self.env["pan.budget.report"]._fields)
        plan.unlink()
        self.assertNotIn(column, self.env["crossovered.budget.lines"]._fields)
        budget = self.budget([({self.col_p: self.a.id}, 1000)])
        self.entry(300, {self.key(self.a): 100})
        self.assertEqual(self.achieved(budget), [300])
