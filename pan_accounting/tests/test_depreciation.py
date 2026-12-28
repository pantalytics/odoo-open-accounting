# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""Assets: who may change them, and depreciation in a locked period."""

import random
from calendar import monthrange
from datetime import date, timedelta

from lxml import etree

from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, new_test_user, tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


class AssetCommon(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        cls.other = cls.setup_other_company(name="Second")["company"]
        cls.bookkeeper = cls.user_of(cls.company, "user")
        cls.stranger = cls.user_of(cls.other, "user")
        cls.invoicing = cls.user_of(cls.company, "invoice")
        cls.fixed = cls.company_data["default_account_assets"]
        cls.profile = cls.env["account.asset.profile"].create(
            {
                "name": "Machines",
                "company_id": cls.company.id,
                "account_asset_id": cls.fixed.id,
                "account_depreciation_id": cls.fixed.copy().id,
                "account_expense_depreciation_id": cls.company_data[
                    "default_account_expense"
                ].id,
                "journal_id": cls.company_data["default_journal_misc"].id,
                "method_number": 1,
                "method_period": "month",
                "open_asset": True,
            }
        )
        cls.asset = cls.env["account.asset"].create(
            {
                "name": "Lathe",
                "profile_id": cls.profile.id,
                "purchase_value": 1200.0,
                "date_start": date(2025, 1, 1),
            }
        )
        cls.asset.compute_depreciation_board()
        cls.asset.validate()
        cls.lines = cls.asset.depreciation_line_ids.filtered(
            lambda line: line.type == "depreciate"
        ).sorted("line_date")

    @classmethod
    def user_of(cls, company, group):
        return new_test_user(
            cls.env,
            login=f"pan_asset_{group}_{company.id}",
            groups=f"base.group_user,account.group_account_{group}",
            company_id=company.id,
            company_ids=[Command.set(company.ids)],
        )

    def board(self, start, years=5, value=6000.0, **vals):
        asset = self.env["account.asset"].create(
            {
                "name": "Press",
                "profile_id": self.profile.id,
                "purchase_value": value,
                "date_start": start,
                "method_time": "year",
                "method_number": years,
                "prorata": True,
                **vals,
            }
        )
        asset.compute_depreciation_board()
        lines = asset.depreciation_line_ids.filtered(lambda ln: ln.type == "depreciate")
        return lines.sorted("line_date")


@tagged("post_install", "-at_install")
class TestDepreciation(AssetCommon):
    # Amounts --------------------------------------------------------------------

    def test_the_same_amount_every_month(self):
        """From the first of a month, also in leap years and a fiscal year from July"""
        for last_month in ("12", "6"):
            self.company.write(
                {
                    "fiscalyear_last_month": last_month,
                    "fiscalyear_last_day": 31 if last_month == "12" else 30,
                }
            )
            for month in range(1, 13):
                for year in (2023, 2024):
                    amounts = self.board(date(year, month, 1)).mapped("amount")
                    self.assertEqual(amounts, [100.0] * 60, f"{year}-{month}")

    def test_a_part_of_the_first_month(self):
        amounts = self.board(date(2024, 4, 16)).mapped("amount")
        self.assertEqual(amounts, [50.0] + [100.0] * 59 + [50.0])

    def test_a_fiscal_year_that_ends_within_a_month(self):
        for month, day in ((7, 15), (4, 5), (2, 28), (12, 30)):
            self.company.write(
                {"fiscalyear_last_month": str(month), "fiscalyear_last_day": day}
            )
            for start in (1, 4, 7, 12):
                amounts = self.board(date(2025, start, 1)).mapped("amount")
                self.assertEqual(amounts, [100.0] * 60, f"{day}-{month} from {start}")

    def test_random_years_starts_and_lives(self):
        rnd = random.Random(2026)
        for _number in range(150):
            month = rnd.randint(1, 12)
            day = rnd.randint(1, monthrange(2025, month)[1])
            self.company.write(
                {"fiscalyear_last_month": str(month), "fiscalyear_last_day": day}
            )
            start = date(2023, 1, 1) + timedelta(days=rnd.randrange(1200))
            years = rnd.randint(1, 10)
            value = rnd.choice((1200.0 * years, round(rnd.uniform(50, 90000), 2)))
            amounts = self.board(start, years, value).mapped("amount")
            what = f"year ends {day}-{month}, from {start}, {years} years, {value}"
            self.assertAlmostEqual(sum(amounts), value, 2, what)
            self.assertGreaterEqual(min(amounts), 0, what)
            per_month = value / years / 12
            # the last line of a fiscal year has the half cents of twelve months
            for amount in amounts[1:-1]:
                self.assertAlmostEqual(amount, per_month, delta=0.07, msg=what)
            # the first and the last are a part of a month
            self.assertLessEqual(max(amounts[0], amounts[-1]), per_month + 0.7, what)
            if start.day == 1:
                self.assertEqual(len(amounts), years * 12, what)

    def test_per_quarter_in_any_fiscal_year(self):
        for month, day in ((12, 31), (1, 31), (7, 15), (5, 31)):
            self.company.write(
                {"fiscalyear_last_month": str(month), "fiscalyear_last_day": day}
            )
            for start in (1, 4, 7, 10):
                lines = self.board(date(2025, start, 1), method_period="quarter")
                self.assertEqual(
                    lines.mapped("amount"), [300.0] * 20, f"{day}-{month} from {start}"
                )

    def test_until_an_end_date(self):
        rnd = random.Random(7)
        for number in range(300):
            month = rnd.choice((12, 12, 6, 7))
            self.company.write(
                {
                    "fiscalyear_last_month": str(month),
                    "fiscalyear_last_day": rnd.choice((15, 30, 31))
                    if month in (7, 12)
                    else 30,
                }
            )
            start = date(2024, 1, 1) + timedelta(days=rnd.randrange(900))
            end = start + timedelta(days=rnd.choice((1, 20, 45, 90, 200, 366, 900)))
            vals = {
                "method_period": rnd.choice(("month", "quarter", "year")),
                "days_calc": rnd.random() < 0.3,
                "prorata": rnd.random() < 0.7,
                "use_leap_years": rnd.random() < 0.3,
            }
            what = f"{number}: {start} to {end}, year ends in {month}, {vals}"
            with self.subTest(what):
                lines = self.board(start, 0, 1000.0, method_end=end, **vals)
                amounts = lines.mapped("amount")
                self.assertAlmostEqual(sum(amounts), 1000.0, 2)
                self.assertGreaterEqual(min(amounts), 0)

    def test_every_way_adds_up(self):
        """All of the value and not more, on days that only go up"""
        for start in (date(2024, 1, 1), date(2024, 2, 29), date(2025, 12, 31)):
            for period in ("month", "quarter", "year"):
                for vals in (
                    {},
                    {"days_calc": True},
                    {"method_time": "number"},
                    {"salvage_value": 99.99},
                    {"method": "degressive", "method_progress_factor": 0.4},
                    {"method": "degr-linear", "method_progress_factor": 0.4},
                ):
                    lines = self.board(start, 3, 1000.0, method_period=period, **vals)
                    what = f"{start} {period} {vals}"
                    expected = 1000.0 - vals.get("salvage_value", 0.0)
                    self.assertAlmostEqual(
                        sum(lines.mapped("amount")), expected, 2, what
                    )
                    self.assertGreater(min(lines.mapped("amount")), 0, what)
                    self.assertEqual(len(set(lines.mapped("line_date"))), len(lines))

    # Rights --------------------------------------------------------------------

    def test_each_company_its_own_lines(self):
        Line = self.env["account.asset.line"].with_user(self.stranger)
        self.assertFalse(Line.search([("id", "in", self.lines.ids)]))
        for act in (
            lambda line: line.read(["amount"]),
            lambda line: line.write({"amount": 1.0}),
            lambda line: line.create_move(),
        ):
            with self.assertRaises(AccessError):
                act(self.lines[0].with_user(self.stranger))
        self.assertTrue(self.lines[0].with_user(self.bookkeeper).read(["amount"]))

    def test_branch_with_the_profile_of_its_parent(self):
        """The entries of an asset of a branch are of the branch"""
        branch = self.env["res.company"].create(
            {"name": "Branch", "parent_id": self.company.id}
        )
        self.cr.precommit.run()
        self.bookkeeper.company_ids |= branch
        profile = self.profile.copy({"account_plus_value_id": self.expense_copy().id})
        profile.account_min_value_id = profile.account_plus_value_id
        # Whichever of the two is on top of the company menu
        for companies in (branch + self.company, self.company + branch):
            Asset = (
                self.env["account.asset"]
                .with_user(self.bookkeeper)
                .with_context(allowed_company_ids=companies.ids)
            )
            asset = Asset.create(
                {
                    "name": f"Of the branch {companies[0].name}",
                    "company_id": branch.id,
                    "profile_id": profile.id,
                    "purchase_value": 1200.0,
                    "date_start": date(2025, 1, 1),
                }
            )
            asset.compute_depreciation_board()
            asset.validate()
            lines = asset.depreciation_line_ids.filtered(
                lambda line: line.type == "depreciate"
            ).sorted("line_date")
            moves = self.env["account.move"].browse(lines[0].create_move())
            # At night, and by hand in the menu
            _made, errors = asset._compute_entries(date(2025, 3, 31))
            self.assertFalse(errors)
            moves |= lines.move_id
            self.assertEqual(len(moves), 3)
            # Taken back, and booked again
            self.env["wiz.asset.move.reverse"].with_user(self.bookkeeper).with_context(
                allowed_company_ids=companies.ids
            ).create(
                {"line_id": lines[2].id, "date_reversal": "2025-03-31"}
            ).reverse_move()
            moves |= lines[2].browse(lines[2].id).move_id | moves.reversal_move_ids
            moves |= self.env["account.move"].browse(lines[2].create_move())
            # Sold
            removal = (
                self.env["account.asset.remove"]
                .with_user(self.bookkeeper)
                .with_context(
                    allowed_company_ids=companies.ids,
                    active_id=asset.id,
                    active_ids=asset.ids,
                    early_removal=True,
                )
                .create({"date_remove": "2025-04-01"})
            )
            sale = self.env["account.move"].search(removal.remove()["domain"])
            self.assertTrue(sale)
            sale.action_post()
            moves |= sale | asset.depreciation_line_ids.move_id
            self.assertEqual(moves.company_id, branch)
            self.assertEqual(moves.journal_id, profile.journal_id)
            self.env.flush_all()
            self.cr.execute(
                """SELECT account_id, company_id, SUM(balance) FROM account_move_line
                    WHERE move_id IN %s AND parent_state = 'posted'
                 GROUP BY account_id, company_id ORDER BY 3""",
                (tuple(moves.ids),),
            )
            # Three months of 100 written off, and 900 lost at the sale
            self.assertEqual(
                [(row[1], float(row[2])) for row in self.cr.fetchall()],
                [
                    (branch.id, -1200.0),
                    (branch.id, 0.0),
                    (branch.id, 300.0),
                    (branch.id, 900.0),
                ],
            )

    def expense_copy(self):
        return self.company_data["default_account_expense"].copy()

    def test_an_unrelated_company_is_still_refused(self):
        asset = self.asset.copy({"name": "Not ours"})
        self.env.user.company_ids |= self.other
        with self.assertRaisesRegex(UserError, "company inconsistencies"):
            asset.company_id = self.other
            asset.depreciation_line_ids[:1].create_move()
        journal = self.env["account.journal"].search(
            [("company_id", "=", self.other.id), ("type", "=", "general")], limit=1
        )
        with self.assertRaisesRegex(UserError, "company inconsistencies"):
            self.profile.journal_id = journal

    def test_invoicing_reads_only(self):
        line = self.lines[0].with_user(self.invoicing)
        self.assertTrue(line.read(["amount"]))
        for act in (
            lambda: line.write({"amount": 1.0}),
            lambda: line.create_move(),
            lambda: line.asset_id.write({"name": "Mine"}),
            lambda: line.asset_id.copy(),
        ):
            with self.assertRaises(AccessError):
                act()
        self.assertFalse(self.lines.move_id)

    def machine(self, day=date(2025, 1, 1), name="Drill"):
        self.fixed.asset_profile_id = self.profile.copy({"open_asset": False})
        return (
            self.env["account.move"]
            .with_user(self.invoicing)
            .create(
                {
                    "move_type": "in_invoice",
                    "partner_id": self.partner_a.id,
                    "invoice_date": day,
                    "date": day,
                    "invoice_line_ids": [
                        Command.create(
                            {
                                "name": name,
                                "price_unit": 600.0,
                                "tax_ids": [],
                                "account_id": self.fixed.id,
                            }
                        )
                    ],
                }
            )
        )

    def test_invoicing_posts_the_bill_of_a_machine(self):
        bill = self.machine()
        bill.action_post()
        asset = bill.invoice_line_ids.sudo().asset_id
        self.assertEqual((asset.name, asset.purchase_value), ("Drill", 600.0))
        bill.button_draft()
        self.assertFalse(asset.exists())
        self.assertEqual(bill.state, "draft")

    def made(self, bill):
        """The assets of a bill, once."""
        assets = bill.invoice_line_ids.sudo().asset_id
        found = self.env["account.asset"].search([("name", "=", "Drill")])
        self.assertEqual(found, assets)
        return assets

    def test_bill_posted_in_every_way(self):
        ahead = date.today() + timedelta(days=30)
        for name, day, post in (
            ("the button", date(2025, 1, 1), lambda bill: bill.action_post()),
            (
                "the list",
                date(2025, 1, 1),
                lambda bill: bill.action_validate_moves_with_confirmation(),
            ),
            ("the list, with the wizard", ahead, self.post_from_the_list),
        ):
            with self.subTest(name):
                bill = self.machine(day)
                post(bill)
                self.assertEqual(bill.state, "posted")
                self.assertEqual(len(self.made(bill)), 1)
                told = bill.sudo().message_ids.filtered(
                    lambda m: "Drill" in (m.body or "")
                )
                self.assertEqual(len(told), 1)
                bill.button_draft()
                self.assertFalse(self.made(bill))

    def post_from_the_list(self, bill):
        action = bill.action_validate_moves_with_confirmation()
        wizard = (
            self.env["validate.account.move"]
            .with_user(self.invoicing)
            .with_context(**action.get("context", {}))
        )
        wizard = (
            wizard.browse(action["res_id"])
            if action.get("res_id")
            else wizard.create({"move_ids": [Command.set(bill.ids)]})
        )
        wizard.force_post = True
        wizard.validate_move()

    def test_bill_without_a_label(self):
        """In a list of bills, say which one."""
        bill = self.machine(name=False)
        with self.assertRaisesRegex(UserError, "label"):
            bill.action_validate_moves_with_confirmation()

    def reverse(self, bill, amount=None):
        wizard = (
            self.env["account.move.reversal"]
            .with_user(self.bookkeeper)
            .with_context(active_model="account.move", active_ids=bill.ids)
            .create({"journal_id": bill.journal_id.id, "date": date(2025, 2, 1)})
        )
        wizard.refund_moves()
        refund = wizard.new_move_ids
        if amount:
            refund.invoice_line_ids.price_unit = amount
        refund.action_post()
        return refund

    def test_bill_of_a_machine_reversed(self):
        bill = self.machine()
        bill.action_post()
        refund = self.reverse(bill)
        self.assertFalse(self.env["account.asset"].search([("name", "=", "Drill")]))
        self.assertFalse(refund.line_ids.asset_id)

    def test_part_of_the_bill_reversed(self):
        """A discount: the machine is still there."""
        bill = self.machine()
        bill.action_post()
        asset = bill.invoice_line_ids.asset_id
        self.reverse(bill, 60.0)
        self.assertTrue(asset.exists())

    # A locked period -----------------------------------------------------------

    def activities(self):
        return self.env["mail.activity"].search(
            [
                ("res_model", "=", "account.journal"),
                ("res_id", "=", self.profile.journal_id.id),
            ]
        )

    def post(self, day):
        return (
            self.env["account.asset.compute"]
            .with_user(self.bookkeeper)
            .create({"date_end": day})
            .asset_compute()
        )

    def test_locked_period(self):
        self.company.fiscalyear_lock_date = date(2025, 10, 31)
        action = self.post(date(2025, 12, 31))
        self.assertEqual(
            self.lines.move_id.mapped("date"), [date(2025, 11, 30), date(2025, 12, 31)]
        )
        self.assertEqual(action["res_model"], "account.asset.compute")
        note = self.env["account.asset.compute"].browse(action["res_id"]).note
        self.assertIn("10 depreciation lines", note)
        activity = self.activities()
        self.assertEqual(activity.user_id, self.bookkeeper)
        self.assertIn("Lathe", activity.note)

        # the next night, and after it was marked as done: not again
        self.post(date(2025, 12, 31))
        self.assertEqual(self.activities(), activity)
        activity.action_feedback()
        self.post(date(2025, 12, 31))
        self.assertFalse(self.activities())

        # the period is opened
        self.company.fiscalyear_lock_date = False
        self.post(date(2025, 12, 31))
        self.assertEqual(
            self.lines.mapped("line_date"), self.lines.mapped("move_id.date")
        )

    def test_job_of_the_night(self):
        self.company.fiscalyear_lock_date = date(2025, 10, 31)
        cron = self.env.ref("account_asset_management.ir_cron_assets_generator")
        # what the scheduler runs, without its own cursor: that does not see this test
        cron.ir_actions_server_id.with_user(cron.user_id).run()
        self.assertEqual(
            self.lines.move_id.mapped("date"), [date(2025, 11, 30), date(2025, 12, 31)]
        )
        self.assertTrue(self.activities().user_id)

    def test_by_hand_from_the_asset(self):
        """What the bookkeeper chooses to post goes on the first open day."""
        self.company.fiscalyear_lock_date = date(2025, 10, 31)
        self.lines[0].with_user(self.bookkeeper).create_move()
        self.assertGreater(self.lines[0].move_id.date, date(2025, 10, 31))


@tagged("post_install", "-at_install")
class TestFirstProfile(AssetCommon):
    """Somebody who does the books alone starts with nothing"""

    def values(self, **vals):
        return {
            "name": "Computers",
            "account_asset_id": self.fixed.copy().id,
            "account_depreciation_id": self.fixed.copy().id,
            "account_expense_depreciation_id": self.company_data[
                "default_account_expense"
            ].id,
            "journal_id": self.company_data["default_journal_misc"].id,
            **vals,
        }

    def test_a_bookkeeper_makes_one(self):
        user = self.bookkeeper
        Profile = self.env["account.asset.profile"].with_user(user)
        profile = Profile.create(self.values())
        account = profile.account_asset_id
        self.assertEqual(account.asset_profile_id, profile)
        profile.method_number = 3
        other = self.fixed.copy()
        profile.account_asset_id = other
        self.assertEqual(other.asset_profile_id, profile)
        asset = (
            self.env["account.asset"]
            .with_user(user)
            .create(
                {
                    "name": "Laptop",
                    "profile_id": profile.id,
                    "purchase_value": 900,
                    "date_start": "2025-01-01",
                }
            )
        )
        self.assertEqual(asset.method_number, 3)
        with self.assertRaises(AccessError):
            account.with_user(user).name = "Mine"
        with self.assertRaises(AccessError):
            account.with_user(user).write({"asset_profile_id": False, "name": "Mine"})
        for other in (self.invoicing, self.user_of(self.company, "readonly")):
            with self.assertRaises(AccessError):
                Profile.with_user(other).create(self.values())

    def test_of_another_company(self):
        user = self.stranger
        profile = self.profile.with_user(user)
        self.assertFalse(profile.search([("company_id", "=", self.company.id)]))
        with self.assertRaises(AccessError):
            profile.name = "Mine"
        with self.assertRaises(AccessError):
            profile.create(self.values(company_id=self.company.id))
        with self.assertRaises(AccessError):
            self.fixed.with_user(user).asset_profile_id = False

    def test_where_it_is(self):
        user = self.bookkeeper
        menu = self.env.ref("account_asset_management.account_asset_profile_menu")
        self.assertIn(
            menu.id, self.env["ir.ui.menu"].with_user(user)._visible_menu_ids()
        )
        action = self.env.ref("account_asset_management.account_asset_profile_action")
        help_text = action.with_user(user)._get_action_dict()["help"]
        self.assertIn('data-method="action_pan_new"', help_text)
        new = self.env["account.asset.profile"].with_user(user).action_pan_new()
        self.assertEqual(new["views"], [(False, "form")])
        help_text = action.with_user(self.invoicing)._get_action_dict()["help"]
        self.assertNotIn("action_pan_new", help_text or "")

    def test_column_on_the_bill(self):
        arch = etree.fromstring(
            self.env["account.move"].get_view(view_type="form")["arch"]
        )
        hidden, shown = arch.findall(
            ".//field[@name='invoice_line_ids']/list/field[@name='asset_profile_id']"
        )
        self.assertEqual(hidden.get("optional"), "hide")
        self.assertFalse(shown.get("optional"))
        self.assertIn("not parent.pan_has_asset_profile", shown.get("column_invisible"))
        bill = self.init_invoice("in_invoice", self.partner_a, amounts=[100])
        self.assertFalse(bill.pan_has_asset_profile)
        bill.invoice_line_ids.asset_profile_id = self.profile
        self.assertTrue(bill.pan_has_asset_profile)
        # Not while somebody types: that takes the cursor away
        bill.invoice_line_ids.asset_profile_id = False
        with Form(bill) as form:
            with form.invoice_line_ids.edit(0) as line:
                line.asset_profile_id = self.profile
            self.assertFalse(form.pan_has_asset_profile)
        self.assertTrue(bill.pan_has_asset_profile)
