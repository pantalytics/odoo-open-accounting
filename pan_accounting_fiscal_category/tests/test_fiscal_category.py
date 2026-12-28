# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from datetime import date

from freezegun import freeze_time

from odoo import Command
from odoo.exceptions import AccessError, ValidationError
from odoo.tests import Form, new_test_user, tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


@tagged("post_install", "-at_install")
@freeze_time("2026-12-20")
class TestFiscalCategory(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        cls.meals, cls.gifts = cls.env["account.account"].create(
            [
                {"name": "Meals", "code": "660001", "account_type": "expense"},
                {"name": "Gifts", "code": "660002", "account_type": "expense"},
            ]
        )
        cls.category = cls.env["pan.fiscal.category"].create(
            {
                "code": "1200",
                "name": "Meals and gifts",
                "account_ids": [Command.set((cls.meals + cls.gifts).ids)],
                "rate_ids": [
                    Command.create({"date_from": "2020-01-01", "rate": 26.5}),
                    Command.create({"date_from": "2026-07-01", "rate": 20}),
                ],
            }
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
                                "account_id": (account or self.meals).id,
                                "balance": amount,
                                **vals,
                            }
                        ),
                        Command.create(
                            {
                                "account_id": self.company_data[
                                    "default_account_revenue"
                                ].id,
                                "balance": -amount,
                            }
                        ),
                    ],
                }
            )
        )
        move.action_post()
        return move

    def totals(self, domain=()):
        groups = self.env["pan.fiscal.report"]._read_group(
            [("company_id", "=", self.company.id), *domain],
            [],
            ["amount:sum", "disallowed:sum", "allowed:sum"],
        )
        return tuple(round(amount, 2) for amount in groups[0])

    def test_rate_of_the_day(self):
        self.book("2019-12-31", 50)  # there was no percentage yet
        self.book("2026-06-30", 100)
        self.book("2026-07-01", 100, self.gifts)
        gbp = self.setup_other_currency("GBP", rates=[("2020-01-01", 0.5)])
        self.book("2026-08-01", 40, amount_currency=20, currency_id=gbp.id)
        self.book("2026-08-02", -10)  # a refund
        self.book("2026-08-03", 1000, self.company_data["default_account_expense"])
        draft = self.book("2026-08-04", 500)
        draft.button_draft()
        disallowed = 100 * 0.265 + 100 * 0.20 + 40 * 0.20 - 10 * 0.20
        self.assertEqual(self.totals(), (280.0, disallowed, 280 - disallowed))
        # A financial year from July to June
        year = [("date", ">=", "2025-07-01"), ("date", "<=", "2026-06-30")]
        self.assertEqual(self.totals(year), (100.0, 26.5, 73.5))
        self.assertEqual(self.category.rate, 20)
        # Each item once, and it opens its entry
        rows = self.env["pan.fiscal.report"].search([])
        self.assertEqual(len(rows), 5)
        self.assertEqual(rows[0].action_open_move()["res_id"], rows[0].move_id.id)
        # A reversed entry leaves nothing
        rows.filtered(lambda r: r.date == date(2026, 6, 30)).move_id._reverse_moves(
            [{"date": date(2026, 6, 30)}], cancel=True
        )
        self.assertEqual(self.totals(year), (0, 0, 0))

    def test_companies(self):
        """A branch uses the categories of its company; another company has its own"""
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
        self.book("2026-07-01", 100, company=branch)
        rows = self.env["pan.fiscal.report"].search([("company_id", "=", branch.id)])
        self.assertEqual(rows.mapped("disallowed"), [20])
        self.assertEqual(rows.category_id, self.category)
        alone = self.env(
            context={**self.env.context, "allowed_company_ids": branch.ids},
            user=new_test_user(
                self.env,
                "branch_reader",
                "account.group_account_readonly",
                company_id=branch.id,
                company_ids=[Command.set(branch.ids)],
            ).id,
        )
        rows = alone["pan.fiscal.report"].search([])
        self.assertEqual(rows.mapped("disallowed"), [20])
        self.assertEqual(rows.category_id.display_name, "1200 Meals and gifts")
        away = alone(context={**self.env.context, "allowed_company_ids": other.ids})
        with self.assertRaises(AccessError):
            away["pan.fiscal.report"].search([])

    def test_shared_account(self):
        """One account of two companies: each its own percentage, and nothing twice"""
        other = self.setup_other_company(name="Other")["company"]
        self.env.user.company_ids += other
        self.env = self.env(
            context={
                **self.env.context,
                "allowed_company_ids": (self.company + other).ids,
            }
        )
        self.meals.sudo().with_company(other).write(
            {"code": "660001", "company_ids": [Command.link(other.id)]}
        )
        self.env["pan.fiscal.category"].create(
            {
                "name": "Representation",
                "company_id": other.id,
                "account_ids": [Command.set(self.meals.ids)],
                "rate_ids": [Command.create({"date_from": "2020-01-01", "rate": 100})],
            }
        )
        self.book("2026-07-01", 100)
        self.assertEqual(self.totals(), (100, 20, 80))

    def test_an_account_counts_once(self):
        with self.assertRaisesRegex(ValidationError, "already"):
            self.env["pan.fiscal.category"].create(
                {"name": "Again", "account_ids": [Command.set(self.meals.ids)]}
            )
        copy = self.category.copy({"account_ids": False})
        self.assertEqual(len(copy.rate_ids), 2)

    def test_roles_and_form(self):
        keeper, reader = (
            new_test_user(self.env, login, group, company_id=self.company.id)
            for login, group in (
                ("fiscal_keeper", "account.group_account_user"),
                ("fiscal_reader", "account.group_account_readonly"),
            )
        )
        with Form(self.env["pan.fiscal.category"].with_user(keeper)) as form:
            form.name = "Cars"
            form.account_ids.add(self.company_data["default_account_expense"])
            with form.rate_ids.new() as rate:
                rate.date_from = "2026-01-01"
                rate.rate = 40
        self.assertEqual(form.record.rate, 40)
        with self.assertRaises(AccessError):
            form.record.with_user(reader).name = "Mine"
