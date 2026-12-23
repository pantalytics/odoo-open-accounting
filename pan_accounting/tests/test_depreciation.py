# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""Assets: who may change them, and depreciation in a locked period."""

from datetime import date, timedelta

from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import new_test_user, tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


@tagged("post_install", "-at_install")
class TestDepreciation(AccountTestInvoicingCommon):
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

    # Amounts --------------------------------------------------------------------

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
