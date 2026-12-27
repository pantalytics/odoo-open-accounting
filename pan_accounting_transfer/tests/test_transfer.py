# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""Balances per account, analytic and month end, by SQL, against sums made by hand."""

from datetime import date, datetime
from random import Random
from unittest.mock import patch

from freezegun import freeze_time
from psycopg2 import IntegrityError
from psycopg2.errors import SerializationFailure

from odoo import Command
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import Form, new_test_user, tagged
from odoo.tools import mute_logger

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


@tagged("post_install", "-at_install")
@freeze_time("2026-04-15")
class TestTransfer(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        cls.env.user.group_ids += cls.env.ref("analytic.group_analytic_accounting")
        cls.rent, cls.one, cls.two, cls.three, cls.bank = cls.set_up(cls.company)
        plan = cls.env["account.analytic.plan"].create({"name": "Departments"})
        cls.sales, cls.factory = cls.env["account.analytic.account"].create(
            [{"name": name, "plan_id": plan.id} for name in ("Sales", "Factory")]
        )

    @classmethod
    def set_up(cls, company):
        Account = cls.env["account.account"].with_company(company)
        return Account.create(
            [
                {"name": name, "code": code, "account_type": kind}
                for name, code, kind in (
                    ("Rent", "650001", "expense"),
                    ("Rent sales", "650011", "expense"),
                    ("Rent factory", "650012", "expense"),
                    ("Rent other", "650013", "expense"),
                    ("Paid", "150001", "asset_current"),
                )
            ]
        )

    def book(self, day, amount, account=None, company=None, **vals):
        move = (
            self.env["account.move"]
            .with_company(company or self.company)
            .create(
                {
                    "date": day,
                    "line_ids": [
                        Command.create(
                            {
                                "account_id": (account or self.rent).id,
                                "balance": amount,
                                **vals,
                            }
                        ),
                        Command.create(
                            {"account_id": self.bank.id, "balance": -amount}
                        ),
                    ],
                }
            )
        )
        move.action_post()
        return move

    def transfer(self, lines, start=True, company=None, **vals):
        company = company or self.company
        transfer = (
            self.env["pan.transfer"]
            .with_company(company)
            .create(
                {
                    "name": "Rent",
                    "company_id": company.id,
                    "date_start": "2026-01-01",
                    "account_ids": [Command.set(self.rent.ids)],
                    "line_ids": [
                        Command.create({"account_id": a.id, "percent": p, **extra})
                        for a, p, extra in lines
                    ],
                    **vals,
                }
            )
        )
        if start:
            transfer.action_start()
        return transfer

    def cron(self):
        self.env.flush_all()
        with self.enter_registry_test_mode():
            self.env.ref(
                "pan_accounting_transfer.ir_cron_transfer"
            ).method_direct_trigger()
        self.env.invalidate_all()

    def balance(self, account, day="2099-12-31", company=None):
        self.env.flush_all()
        self.env.cr.execute(
            """SELECT COALESCE(SUM(balance), 0) FROM account_move_line
               WHERE account_id = %s AND date <= %s AND company_id = %s
                 AND parent_state = 'posted'""",
            (account.id, day, (company or self.company).id),
        )
        return float(self.env.cr.fetchone()[0])

    def check(self, expected, company=None):
        """{day: (rent, one, two)}"""
        for day, amounts in expected.items():
            for account, amount in zip(
                (self.rent, self.one, self.two), amounts, strict=True
            ):
                self.assertAlmostEqual(
                    self.balance(account, day, company), amount, 2, (day, account.name)
                )

    # ---------------------------------------------------------------------------------

    def test_every_month(self):
        self.book("2025-12-31", 5000)  # before the first day
        self.book("2026-01-05", 1000)
        self.book("2026-02-05", 1000.01)
        self.book("2026-04-05", 400)  # this month is not over
        transfer = self.transfer([(self.one, 60, {}), (self.two, 25, {})])
        self.check(
            {
                "2026-01-30": (6000, 0, 0),
                "2026-01-31": (5150, 600, 250),
                "2026-02-28": (5300, 1200.01, 500),
                "2026-04-30": (5700.0, 1200.01, 500),
            }
        )
        self.assertEqual(
            transfer.move_ids.sorted("date").mapped("date"),
            [date(2026, 1, 31), date(2026, 2, 28)],
        )
        # Again: nothing
        transfer.action_run()
        self.cron()
        self.assertEqual(transfer.move_count, 2)
        with freeze_time("2026-05-01"):
            self.cron()
        self.check({"2026-04-30": (5360, 1440.01, 600)})

    def test_late_changed_and_reversed(self):
        first = self.book("2026-01-05", 1000)
        self.book("2026-02-05", 1000)
        transfer = self.transfer([(self.one, 50, {}), (self.two, 50, {})])
        self.book("2026-01-20", 100)
        first._reverse_moves([{"date": date(2026, 3, 1)}], cancel=True)
        transfer.action_run()
        self.check(
            {
                "2026-01-31": (0, 550, 550),
                "2026-02-28": (0, 1050, 1050),
                "2026-03-31": (0, 550, 550),
            }
        )
        # Somebody takes back an entry of the transfer: the next run makes it again
        move = transfer.move_ids.sorted("id")[0]
        move._reverse_moves([{"date": move.date}], cancel=True)
        self.check({"2026-01-31": (1000, 50, 50)})
        transfer.action_run()
        self.check({"2026-01-31": (0, 550, 550), "2026-03-31": (0, 550, 550)})

    def test_locked_period(self):
        self.book("2026-01-05", 1000)
        transfer = self.transfer([(self.one, 100, {})])
        self.company.fiscalyear_lock_date = "2026-01-31"
        self.book("2026-02-01", 200)
        self.company.fiscalyear_lock_date = False
        self.book("2026-01-06", 10)
        self.company.fiscalyear_lock_date = "2026-01-31"
        transfer.action_run()
        self.check({"2026-01-31": (10, 1000, 0), "2026-02-28": (0, 1210, 0)})
        # Back to draft: the closed month stays, and is taken back in the open one
        transfer.action_draft()
        self.check({"2026-01-31": (10, 1000, 0)})
        self.assertAlmostEqual(self.balance(self.one), 0, 2)
        self.assertAlmostEqual(self.balance(self.rent), 1210, 2)

    def test_filters(self):
        """The first line that fits takes it; the rest is for the lines without"""
        with_sales = {"analytic_distribution": {str(self.sales.id): 100}}
        both = {
            "analytic_distribution": {str(self.sales.id): 40, str(self.factory.id): 60}
        }
        self.book("2026-01-05", 100, **with_sales)
        self.book("2026-01-06", 50, **both)
        self.book("2026-01-07", 30, partner_id=self.partner_a.id)
        self.book("2026-01-08", 7, partner_id=self.partner_a.id, **with_sales)
        self.book("2026-01-09", 11)
        self.transfer(
            [
                (self.one, 100, {"partner_ids": [Command.set(self.partner_a.ids)]}),
                (self.two, 80, {"analytic_account_ids": [Command.set(self.sales.ids)]}),
                (self.three, 100, {}),
            ]
        )
        # sales: 100 and 0.4 * 50, for 80%; the 0.6 * 50 of the factory fits none
        self.check({"2026-01-31": (24, 37, 96)})
        self.assertAlmostEqual(self.balance(self.three), 11 + 30, 2)
        # The departments keep what is theirs
        for analytic in (self.sales, self.factory):
            items = self.env["account.analytic.line"].search(
                [("auto_account_id", "=", analytic.id)]
            )
            spent = {
                self.sales: -(100 + 0.4 * 50 + 7),
                self.factory: -0.6 * 50,
            }[analytic]
            self.assertAlmostEqual(sum(items.mapped("amount")), spent, 2)

    def test_foreign_currency_quarter_and_last_day(self):
        currency = self.setup_other_currency("GBP", rates=[("2020-01-01", 0.5)])
        self.book("2026-01-05", 200, amount_currency=100, currency_id=currency.id)
        self.book("2026-02-05", -200, amount_currency=-90, currency_id=currency.id)
        self.book("2026-02-06", 90.4)
        transfer = self.transfer(
            [(self.one, 100, {})], frequency="quarter", date_stop="2026-02-10"
        )
        self.assertEqual(transfer.move_ids.date, date(2026, 2, 10))
        self.check({"2026-02-10": (0, 90.4, 0)})
        transfer.date_stop = "2026-03-31"
        self.book("2026-03-05", 9.6)
        transfer.action_run()
        self.check({"2026-03-31": (0, 100, 0)})
        with self.assertRaisesRegex(UserError, "already"):
            transfer.date_stop = "2026-03-01"

    def test_year_that_ends_in_june(self):
        self.book("2024-07-01", 100)
        self.book("2025-06-30", 20)
        self.book("2025-07-01", 3)
        transfer = self.transfer(
            [(self.one, 100, {})], frequency="year", date_start="2024-07-01"
        )
        self.assertEqual(transfer.move_ids.date, date(2025, 6, 30))
        self.check({"2025-06-30": (0, 120, 0), "2026-04-15": (3, 120, 0)})

    def test_random_against_plain_sums(self):
        random = Random(7)
        with freeze_time("2026-12-31"):
            shares = (33.33, 41.7)
            entries, transfer = (
                [],
                self.transfer([(self.one, shares[0], {}), (self.two, shares[1], {})]),
            )
            for _round in range(6):
                for _entry in range(12):
                    day = date(2026, random.randint(1, 12), random.randint(1, 28))
                    amount = random.randint(-99999, 99999) / 100
                    entries.append((day, amount))
                    self.book(day, amount)
                transfer.action_run()
                for month in range(1, 12):
                    end = date(2026, month + 1, 1).toordinal() - 1
                    end = date.fromordinal(end)
                    total = sum(amount for day, amount in entries if day <= end)
                    one, two = (total * share / 100 for share in shares)
                    for account, amount in (
                        (self.one, one),
                        (self.two, two),
                        (self.rent, total - one - two),
                    ):
                        self.assertAlmostEqual(
                            self.balance(account, end), amount, delta=0.0151
                        )

    def test_two_companies_and_branch(self):
        self.book("2026-01-05", 1000)
        self.transfer([(self.one, 100, {})])
        mine = self.rent, self.one
        branch = self.env["res.company"].create(
            {"name": "Branch", "parent_id": self.company.id}
        )
        self.cr.precommit.run()
        other = self.setup_other_company(name="Other")["company"]
        self.env.user.company_ids += branch + other
        self.env = self.env(
            context={
                **self.env.context,
                "allowed_company_ids": (self.company + branch + other).ids,
            }
        )
        self.book("2026-01-05", 70, company=branch)
        self.transfer([(self.two, 50, {})], company=branch)
        self.check({"2026-01-31": (35, 0, 35)}, branch)
        self.check({"2026-01-31": (0, 1000, 0)})
        self.rent, self.one, self.two, self.three, self.bank = self.set_up(other)
        self.book("2026-01-05", 8, company=other)
        self.transfer([(self.two, 100, {})], company=other)
        self.check({"2026-01-31": (0, 0, 8)}, other)
        with self.assertRaises(UserError):
            self.transfer([(mine[1], 100, {})], company=other)

    def test_refusals(self):
        for lines, text in (
            ([(self.one, 60, {}), (self.two, 50, {})], "more than 100"),
            ([(self.rent, 60, {})], "both sides"),
            ([(self.company_data["default_account_receivable"], 60, {})], "cannot be"),
        ):
            with self.assertRaisesRegex(ValidationError, text), self.cr.savepoint():
                self.transfer(lines)
        transfer = self.transfer([(self.one, 60, {})])
        with self.assertRaisesRegex(UserError, "back to draft"):
            transfer.line_ids.percent = 5
        with self.assertRaisesRegex(UserError, "back to draft"):
            transfer.write({"line_ids": [Command.clear()]})
        with self.assertRaisesRegex(UserError, "back to draft"):
            transfer.unlink()
        with self.assertRaisesRegex(UserError, "running already"):
            transfer.action_start()
        copy = transfer.copy()
        self.assertEqual((copy.state, copy.line_ids.percent), ("draft", 60))
        copy.line_ids.unlink()
        with self.assertRaisesRegex(UserError, "Fill in"):
            copy.action_start()
        transfer.action_draft()
        (transfer + copy).unlink()

    def test_roles_and_form(self):
        self.book("2026-01-05", 1000)
        keeper, reader = (
            new_test_user(self.env, login, group, company_id=self.company.id)
            for login, group in (
                ("transfer_keeper", "account.group_account_user"),
                ("transfer_reader", "account.group_account_readonly"),
            )
        )
        with Form(self.env["pan.transfer"].with_user(keeper)) as form:
            form.name = "Rent"
            form.date_start = "2026-01-01"
            form.account_ids.add(self.rent)
            with form.line_ids.new() as line:
                line.account_id = self.one
        transfer = form.record
        transfer.action_start()
        self.check({"2026-01-31": (0, 1000, 0)})
        with self.assertRaises(AccessError):
            transfer.with_user(reader).action_draft()
        with self.assertRaises(AccessError):
            transfer.with_user(reader).action_run()
        # Not the last number any more, and the bookkeeper still gets it back
        self.book("2026-01-31", 5, account=self.two)
        transfer.with_user(keeper).action_draft()
        self.check({"2026-01-31": (1000, 0, 5)})

    def test_archived_and_deleted(self):
        self.book("2026-01-05", 100, partner_id=self.partner_a.id)
        self.book("2026-01-06", 50)
        self.book("2026-01-07", 7, account=self.three)
        only = {"partner_ids": [Command.set(self.partner_a.ids)]}
        by_sales = {"analytic_account_ids": [Command.set(self.sales.ids)]}
        transfer = self.transfer(
            [(self.one, 100, only), (self.two, 100, by_sales)],
            account_ids=[Command.set((self.rent + self.three).ids)],
        )
        self.partner_a.active = self.sales.active = self.three.active = False
        self.env.invalidate_all()
        transfer.action_run()
        self.assertEqual(transfer.move_count, 1)
        self.check({"2026-01-31": (50, 100, 0)})
        for record in (self.partner_a, self.sales):
            with (
                self.assertRaises(IntegrityError),
                mute_logger("odoo.sql_db"),
                self.cr.savepoint(),
            ):
                record.with_context(force=True).unlink()

    def test_plans_apart(self):
        """Two plans that are each filled in for all of it: half of the half"""
        plan = self.env["account.analytic.plan"].create({"name": "Projects"})
        house = self.env["account.analytic.account"].create(
            {"name": "House", "plan_id": plan.id}
        )
        spread = {str(self.sales.id): 50, str(self.factory.id): 50, str(house.id): 40}
        self.book("2026-01-05", 1000, analytic_distribution=spread)
        self.transfer(
            [
                (
                    self.one,
                    100,
                    {"analytic_account_ids": [Command.set(self.sales.ids)]},
                ),
                (self.two, 100, {"analytic_account_ids": [Command.set(house.ids)]}),
            ]
        )
        # one: 50%. two: of the other 50%, 40%
        self.check({"2026-01-31": (300, 500, 200)})
        for analytic, spent in ((self.sales, 500), (self.factory, 500), (house, 400)):
            items = self.env["account.analytic.line"].search(
                [("auto_account_id", "=", analytic.id)]
            )
            found = items or self.env["account.analytic.line"].search(
                [(f"x_plan{plan.id}_id", "=", analytic.id)]
            )
            self.assertAlmostEqual(-sum(found.mapped("amount")), spent, 2)

    def test_reversal_that_is_not_posted(self):
        self.book("2026-01-05", 100)
        transfer = self.transfer([(self.one, 100, {})])
        reversal = transfer.move_ids._reverse_moves([{"date": date(2026, 6, 1)}])
        self.assertEqual(reversal.state, "draft")
        transfer.action_draft()
        self.check({"2026-04-15": (100, 0, 0)})
        self.assertFalse(reversal.exists())
        transfer.line_ids.account_id = self.two
        transfer.action_start()
        self.check({"2026-04-15": (0, 0, 100)})

    def test_draft_in_a_locked_month(self):
        self.book("2026-01-05", 100)
        transfer = self.transfer([(self.one, 100, {})])
        transfer.move_ids.button_draft()
        self.company.fiscalyear_lock_date = "2026-01-31"
        transfer.action_draft()
        self.check({"2026-04-15": (100, 0, 0)})

    def test_later_start_after_a_lock(self):
        self.book("2026-01-05", 100)
        transfer = self.transfer([(self.one, 100, {})])
        self.company.fiscalyear_lock_date = "2026-01-31"
        self.book("2026-02-05", 70)
        transfer.action_draft()
        transfer.date_start = "2026-02-01"
        transfer.action_start()
        self.check({"2026-04-15": (100, 70, 0)})

    def test_hand_changes_an_entry(self):
        """Somebody puts another account in an entry of the transfer: made right again"""
        self.book("2026-01-05", 100)
        transfer = self.transfer([(self.one, 100, {})])
        move = transfer.move_ids
        move.button_draft()
        move.line_ids.filtered(
            lambda item: item.account_id == self.one
        ).account_id = self.two
        move.action_post()
        self.check({"2026-01-31": (0, 0, 100)})
        transfer.action_run()
        self.check({"2026-01-31": (0, 100, 0)})

    def test_transfers_together(self):
        self.book("2026-01-05", 100)
        first = self.transfer([(self.one, 100, {})], date_stop="2026-02-28")
        with self.assertRaisesRegex(UserError, "already"), self.cr.savepoint():
            self.transfer([(self.two, 100, {})])
        # One after the other is fine, until the first one is made longer
        later = self.transfer([(self.two, 100, {})], date_start="2026-03-01")
        with self.assertRaisesRegex(UserError, "already"), self.cr.savepoint():
            first.date_stop = False
        later.active = False
        first.date_stop = False
        with self.assertRaisesRegex(UserError, "already"), self.cr.savepoint():
            later.active = True
        self.transfer([(self.two, 100, {})], account_ids=[Command.set(self.one.ids)])
        with self.assertRaisesRegex(UserError, "comes back"), self.cr.savepoint():
            self.transfer(
                [(self.rent, 100, {})], account_ids=[Command.set(self.two.ids)]
            )
        self.cron()
        self.cron()
        self.check({"2026-01-31": (0, 0, 100)})

    def test_says_what_it_did(self):
        self.book("2026-04-02", 100)
        transfer = self.transfer([(self.one, 100, {})], date_start="2026-04-01")
        self.assertEqual(transfer.date_next, date(2026, 4, 30))
        action = transfer.action_run()
        self.assertEqual(action["params"]["message"], "New entries: 0")
        with freeze_time("2026-05-01"):
            transfer.invalidate_recordset()
            self.assertEqual(transfer.date_next, date(2026, 5, 31))
            action = transfer.action_run()
            transfer.date_stop = "2026-04-30"
            self.assertFalse(transfer.date_next)
        self.assertEqual(action["params"]["message"], "New entries: 1")

    def test_rows_with_other_plans(self):
        """Half to Sales with a project, half to Factory without: they divide it"""
        plan = self.env["account.analytic.plan"].create({"name": "Projects"})
        project = self.env["account.analytic.account"].create(
            {"name": "New shop", "plan_id": plan.id}
        )
        both = f"{self.sales.id},{project.id}"
        self.book(
            "2026-01-05",
            1000,
            analytic_distribution={both: 50, str(self.factory.id): 50},
        )
        transfer = self.transfer(
            [
                (
                    self.one,
                    100,
                    {"analytic_account_ids": [Command.set(self.sales.ids)]},
                ),
                (
                    self.two,
                    100,
                    {"analytic_account_ids": [Command.set(self.factory.ids)]},
                ),
                (self.three, 100, {}),
            ]
        )
        self.check({"2026-01-31": (0, 500, 500)})
        self.assertEqual(self.balance(self.three), 0)
        keys = {
            key
            for item in transfer.move_ids.line_ids
            for key in item.analytic_distribution
        }
        self.assertEqual(keys, {both, str(self.factory.id)})

    def test_rows_with_one_plan_and_with_both(self):
        """Sales and the shop 50, Factory 50, the web shop 50: each plan is 100"""
        plan = self.env["account.analytic.plan"].create({"name": "Projects"})
        shop, web = self.env["account.analytic.account"].create(
            [{"name": name, "plan_id": plan.id} for name in ("Shop", "Web")]
        )
        rows = {
            f"{self.sales.id},{shop.id}": 50,
            str(self.factory.id): 50,
            str(web.id): 50,
        }
        self.book("2026-01-05", 1000, analytic_distribution=rows)
        self.transfer(
            [
                (
                    self.one,
                    100,
                    {"analytic_account_ids": [Command.set(self.sales.ids)]},
                ),
                (self.two, 100, {}),
            ]
        )
        self.check({"2026-01-31": (0, 500, 500)})
        for account in (self.sales, self.factory, shop, web):
            items = self.env["account.analytic.line"].search(
                [(account.plan_id._column_name(), "=", account.id)]
            )
            left = {}
            for item in items:
                ledger = item.general_account_id
                left[ledger] = left.get(ledger, 0) + item.amount
            self.assertAlmostEqual(left[self.rent], 0, 2)
            self.assertAlmostEqual(sum(left.values()), -500, 2)

    def test_more_than_all_or_less_than_nothing(self):
        for sales, factory in ((130, 0), (-50, 150), (150, -50), (-100, 0), (50, -50)):
            shares = {str(self.sales.id): sales, str(self.factory.id): factory}
            shares = {key: share for key, share in shares.items() if share}
            for sign in (1, -1):
                move = self.book(
                    "2026-01-05", sign * 1000, analytic_distribution=shares
                )
                transfer = self.transfer(
                    [
                        (
                            self.one,
                            100,
                            {"analytic_account_ids": [Command.set(self.sales.ids)]},
                        )
                    ]
                )
                self.check({"2026-01-31": (0, sign * 1000, 0)})
                items = self.env["account.analytic.line"].search(
                    [("move_line_id.move_id", "in", (move | transfer.move_ids).ids)]
                )
                for analytic, share in ((self.sales, sales), (self.factory, factory)):
                    mine = items.filtered(
                        lambda item, a=analytic: item[a.plan_id._column_name()] == a
                    )
                    for account, amount in (
                        (self.rent, 0),
                        (self.one, -sign * 10 * share),
                    ):
                        spent = mine.filtered(
                            lambda item, a=account: item.general_account_id == a
                        )
                        self.assertAlmostEqual(sum(spent.mapped("amount")), amount, 2)
                transfer.action_draft()
                move.button_draft()

    def test_half_or_twice_reversed(self):
        for half in (True, False):
            self.book("2026-01-05", 1000)
            transfer = self.transfer([(self.one, 100, {})], date_stop="2026-01-31")
            back = transfer.move_ids._reverse_moves([{"date": "2026-01-31"}])
            if half:
                back.write(
                    {
                        "line_ids": [
                            Command.update(item.id, {"balance": item.balance / 2})
                            for item in back.line_ids
                        ]
                    }
                )
            back.action_post()
            if not half:
                back._reverse_moves([{"date": "2026-01-31"}], cancel=True)
            total = self.balance(self.rent) + self.balance(self.one)
            transfer.action_draft()
            self.assertAlmostEqual(self.balance(self.rent), total, 2)
            self.assertAlmostEqual(self.balance(self.one), 0, 2)

    def test_end_after_a_reversal(self):
        self.book("2026-01-05", 100)
        self.book("2026-02-05", 50)
        transfer = self.transfer([(self.one, 100, {})])
        late = transfer.move_ids.sorted("date")[-1]
        late._reverse_moves([{"date": late.date}], cancel=True)
        transfer.date_stop = "2026-01-31"
        self.check({"2026-04-30": (50, 100, 0)})
        self.company.fiscalyear_lock_date = "2026-01-31"
        transfer.action_draft()
        transfer.date_stop = "2026-01-15"
        self.assertEqual(transfer.date_stop, date(2026, 1, 15))

    def test_what_an_earlier_transfer_takes_back(self):
        """The rent of January is not of the transfer that starts in February"""
        self.book("2026-01-05", 1000)
        first = self.transfer([(self.one, 100, {})], date_stop="2026-01-31")
        self.company.fiscalyear_lock_date = "2026-01-31"
        first.action_draft()
        self.check({"2026-02-28": (1000, 0, 0)})
        self.book("2026-02-05", 7)
        self.transfer([(self.two, 100, {})], date_start="2026-02-01")
        self.check({"2026-04-30": (1000, 0, 7)})

    def test_state_not_by_hand(self):
        self.book("2026-01-05", 1000)
        transfer = self.transfer([(self.one, 100, {})])
        user = new_test_user(
            self.env,
            "transfer_hand",
            "account.group_account_user",
            company_id=self.company.id,
        )
        own = transfer.with_user(user)
        own.action_run()
        self.assertTrue(own.move_ids)
        with self.assertRaisesRegex(UserError, "with the buttons only"):
            own.state = "draft"
        with self.assertRaisesRegex(UserError, "with the buttons only"):
            own.move_ids[0].pan_transfer_id = False

    def test_invoice_with_a_link_stays(self):
        """From before a user could not give one. No button takes an invoice back"""
        invoice = self.init_invoice("out_invoice", amounts=[100], post=True)
        self.book("2026-01-10", 1000)
        transfer = self.transfer([(self.one, 100, {})])
        invoice.sudo().pan_transfer_id = transfer
        transfer.action_draft()
        self.assertEqual(invoice.state, "posted")
        self.assertFalse(invoice.reversal_move_ids)
        self.assertEqual(self.balance(self.one), 0)

    def test_one_that_somebody_has(self):
        """The others go on, and this one comes a few minutes later"""
        self.book("2026-01-10", 1000)
        held, changed, free = (
            self.transfer([(account, 10, {})], start=False)
            for account in (self.one, self.two, self.three)
        )
        (held + changed + free).sudo().write({"state": "running"})
        run = type(free)._pan_run
        where = "odoo.addons.pan_accounting_transfer.models.pan_transfer"

        def runs(transfer):
            if transfer == changed:
                raise SerializationFailure("changed by somebody else")
            return run(transfer)

        with (
            patch(f"{where}.take_free", lambda records: records - held),
            patch.object(type(free), "_pan_run", runs),
        ):
            self.cron()
        self.assertEqual(
            [bool(transfer.move_ids) for transfer in held + changed + free],
            [False, False, True],
        )
        cron = self.env.ref("pan_accounting_transfer.ir_cron_transfer")
        again = [("cron_id", "=", cron.id), ("call_at", ">", datetime.now())]
        self.assertEqual(self.env["ir.cron.trigger"].search_count(again), 1)
        self.cron()
        self.assertTrue(all(transfer.move_ids for transfer in held + changed + free))
