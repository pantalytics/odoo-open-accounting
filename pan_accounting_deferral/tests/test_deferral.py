# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""What the journal items say at every month end, against sums made here by hand."""

from datetime import date
from unittest.mock import patch

from freezegun import freeze_time
from lxml import etree

from odoo import Command, fields
from odoo.exceptions import RedirectWarning, UserError, ValidationError
from odoo.tests import Form, new_test_user, tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.addons.pan_accounting.locking import wait_for
from odoo.addons.pan_accounting_deferral import hooks
from odoo.addons.pan_accounting_deferral.wizards import pan_deferral_cutoff


@tagged("post_install", "-at_install")
@freeze_time("2026-12-20")
class TestDeferral(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        cls.expense = cls.company_data["default_account_expense"]
        cls.revenue = cls.company_data["default_account_revenue"]
        cls.set_up_company(cls.company)

    @classmethod
    def set_up_company(cls, company):
        Account = cls.env["account.account"].with_company(company)
        company.pan_deferred_expense_account_id = Account.create(
            {
                "name": "Paid in advance",
                "code": "199001",
                "account_type": "asset_prepayments",
            }
        )
        company.pan_deferred_revenue_account_id = Account.create(
            {
                "name": "Received in advance",
                "code": "299001",
                "account_type": "liability_current",
            }
        )
        company.pan_deferral_method = "month"
        company.restrictive_audit_trail = False

    def test_dates_on_the_screen(self):
        """No columns for dates, until a line has them or its product asks for them"""
        arch = etree.fromstring(
            self.env["account.move"].get_view(view_type="form")["arch"]
        )
        for name in ("start_date", "end_date"):
            hidden, shown = arch.findall(
                f".//field[@name='invoice_line_ids']/list/field[@name='{name}']"
            )
            self.assertEqual(hidden.get("optional"), "hide")
            self.assertEqual(hidden.get("column_invisible"), "parent.pan_has_dates")
            self.assertFalse(shown.get("optional"))
            self.assertEqual(shown.get("column_invisible"), "not parent.pan_has_dates")
            self.assertEqual(shown.get("required"), "must_have_dates")
        self.product_b.must_have_dates = True
        bill = Form(
            self.env["account.move"].with_context(default_move_type="in_invoice")
        )
        self.assertFalse(bill.pan_has_dates)
        with bill.invoice_line_ids.new() as line:
            line.product_id = self.product_a
        self.assertFalse(bill.pan_has_dates)
        with bill.invoice_line_ids.edit(0) as line:
            line.product_id = self.product_b
            line.start_date, line.end_date = "2025-01-01", "2025-12-31"
        self.assertTrue(bill.pan_has_dates)
        dated = self.book(
            lines=[(100, "2025-01-01", "2025-12-31", {})], day="2025-01-10", post=False
        )
        self.assertTrue(dated.pan_has_dates)

    def test_the_cursor_stays(self):
        """Other columns while somebody types put the end date in the description"""
        bill = self.book(lines=[(100, False, False, {})], post=False)
        with Form(bill) as form:
            with form.invoice_line_ids.edit(0) as line:
                line.start_date = line.end_date = "2025-01-01"
            self.assertFalse(form.pan_has_dates)
        self.assertTrue(bill.pan_has_dates)

    def book(
        self, move_type="in_invoice", day="2025-01-10", lines=(), post=True, **vals
    ):
        move = self.env["account.move"].create(
            {
                "move_type": move_type,
                "partner_id": self.partner_a.id,
                "invoice_date": day,
                "date": day,
                "invoice_line_ids": [
                    Command.create(
                        {
                            "name": "A year",
                            "price_unit": amount,
                            "start_date": start,
                            "end_date": end,
                            "tax_ids": [Command.clear()],
                            **extra,
                        }
                    )
                    for amount, start, end, extra in lines
                ],
                **vals,
            }
        )
        if post:
            move.action_post()
        return move

    def balance(self, account, day, company=None):
        """The posted items of an account up to a day, straight from the table"""
        self.env.flush_all()
        self.env.cr.execute(
            """SELECT COALESCE(SUM(balance), 0) FROM account_move_line
               WHERE account_id = %s AND date <= %s AND parent_state = 'posted'
                 AND company_id = %s""",
            (account.id, day, (company or self.company).id),
        )
        return float(self.env.cr.fetchone()[0])

    def check(self, account, deferred, expected):
        """{day: (recognized, still deferred)}"""
        for day, (recognized, ahead) in expected.items():
            self.assertAlmostEqual(self.balance(account, day), recognized, 2, day)
            self.assertAlmostEqual(self.balance(deferred, day), ahead, 2, day)

    @property
    def prepaid(self):
        return self.company.pan_deferred_expense_account_id

    @property
    def unearned(self):
        return self.company.pan_deferred_revenue_account_id

    # ---------------------------------------------------------------------------

    def test_bill_over_a_year(self):
        bill = self.book(lines=[(1200, "2025-01-01", "2025-12-31", {})])
        self.assertEqual(bill.pan_deferral_entry_count, 13)
        self.assertEqual(set(bill.pan_deferral_entry_ids.mapped("state")), {"posted"})
        self.check(
            self.expense,
            self.prepaid,
            {
                "2025-01-10": (0, 1200),
                "2025-01-31": (100, 1100),
                "2025-08-30": (700, 500),
                "2025-08-31": (800, 400),
                "2025-12-31": (1200, 0),
            },
        )

    def test_invoice_with_the_fiscal_year_from_july(self):
        """The year ends on 30 June, the subscription runs from April to March."""
        self.company.write({"fiscalyear_last_day": 30, "fiscalyear_last_month": "6"})
        self.book("out_invoice", "2025-03-20", [(1200, "2025-04-01", "2026-03-31", {})])
        self.check(
            self.revenue,
            self.unearned,
            {
                "2025-03-31": (0, -1200),
                "2025-06-30": (-300, -900),
                "2026-06-30": (-1200, 0),
            },
        )

    def test_based_on(self):
        """A year from the 16th, in each of the three ways. The first and the last month
        are a half, a whole and none, or as many days as they have."""
        for method, expected in (
            (
                "month",
                {
                    "2025-04-30": (50, 1150),
                    "2025-05-31": (150, 1050),
                    "2026-03-31": (1150, 50),
                    "2026-04-30": (1200, 0),
                },
            ),
            (
                "full_month",
                {
                    "2025-04-30": (100, 1100),
                    "2025-05-31": (200, 1000),
                    "2026-03-31": (1200, 0),
                    "2026-04-30": (1200, 0),
                },
            ),
            (
                "day",  # 15, 46 and 350 of 365 days
                {
                    "2025-04-30": (49.32, 1150.68),
                    "2025-05-31": (151.23, 1048.77),
                    "2026-03-31": (1150.68, 49.32),
                    "2026-04-30": (1200, 0),
                },
            ),
        ):
            with self.subTest(method):
                self.company.pan_deferral_method = method
                bill = self.book(
                    day="2025-04-16", lines=[(1200, "2025-04-16", "2026-04-15", {})]
                )
                self.check(self.expense, self.prepaid, expected)
                bill.button_draft()
                self.check(self.expense, self.prepaid, {"2026-04-30": (0, 0)})

    def test_future_entries_wait(self):
        bill = self.book(
            day="2026-12-10", lines=[(1200, "2026-12-01", "2027-11-30", {})]
        )
        entries = bill.pan_deferral_entry_ids.sorted("date")
        self.assertEqual(entries.mapped("state"), ["posted"] + ["draft"] * 12)
        self.assertEqual(set(entries[1:].mapped("auto_post")), {"at_date"})
        with freeze_time("2027-02-28"):
            entries.filtered(
                lambda e: e.state == "draft" and e.date <= fields.Date.today()
            )._post()
        self.check(
            self.expense,
            self.prepaid,
            {"2027-01-31": (200, 1000), "2027-12-31": (300, 900)},
        )

    def test_booked_late(self):
        """A bill of August about the year: what is past is a cost of August."""
        self.book(day="2025-08-15", lines=[(1200, "2025-01-01", "2025-12-31", {})])
        self.check(
            self.expense,
            self.prepaid,
            {
                "2025-07-31": (0, 0),
                "2025-08-31": (800, 400),
                "2025-09-30": (900, 300),
            },
        )

    def test_nothing_to_defer(self):
        for lines in (
            [(100, "2025-01-01", "2025-01-31", {})],
            [(100, "2024-10-01", "2024-12-31", {})],
            [(100, False, False, {})],
            [(100, "2025-01-01", "2025-12-31", {"account_id": self.prepaid.id})],
        ):
            self.assertFalse(self.book(lines=lines).pan_deferral_entry_ids)

    def test_two_lines_and_a_credit_note(self):
        bill = self.book(
            lines=[
                (1200, "2025-01-01", "2025-12-31", {}),
                (300, "2025-02-01", "2025-04-30", {}),
                (50, False, False, {}),
            ]
        )
        self.check(self.expense, self.prepaid, {"2025-03-31": (550, 1000)})
        refund = bill._reverse_moves(
            [{"date": date(2025, 5, 10), "invoice_date": date(2025, 5, 10)}],
            cancel=True,
        )
        self.assertEqual(refund.state, "posted")
        self.check(
            self.expense,
            self.prepaid,
            {
                # April: 4 x 100 + 3 x 100 + 50
                "2025-04-30": (750, 800),
                # the credit note takes back what was a cost up to May, and the rest
                "2025-05-31": (0, 0),
                "2025-10-31": (0, 0),
                "2026-01-31": (0, 0),
            },
        )

    def test_credit_for_a_part(self):
        self.book(lines=[(1200, "2025-01-01", "2025-12-31", {})])
        self.book("in_refund", "2025-07-05", [(600, "2025-07-01", "2025-12-31", {})])
        self.check(
            self.expense,
            self.prepaid,
            {
                "2025-06-30": (600, 600),
                "2025-07-31": (600, 0),
                "2025-12-31": (600, 0),
            },
        )

    def test_foreign_currency(self):
        """The rate of the bill stays, whatever the rate does in the months after it."""
        currency = self.setup_other_currency("CHF", rates=[("2025-01-01", 2.0)])
        self.env["res.currency.rate"].create(
            {
                "name": "2025-06-01",
                "rate": 4.0,
                "currency_id": currency.id,
                "company_id": self.company.id,
            }
        )
        bill = self.book(
            lines=[(1000, "2025-01-01", "2025-12-31", {})], currency_id=currency.id
        )
        # 1000 at 2 for 1 is 500
        self.check(
            self.expense,
            self.prepaid,
            {
                "2025-01-31": (41.67, 458.33),
                "2025-06-30": (250, 250),
                "2025-12-31": (500, 0),
            },
        )
        entries = bill.pan_deferral_entry_ids
        self.assertEqual(entries.line_ids.currency_id, self.company.currency_id)

    def test_currency_without_decimals(self):
        """100 over 7 months in a currency with whole units only"""
        yen = self.env.ref("base.JPY")
        yen.active = True
        company = self.setup_other_company(name="Yen", currency_id=yen.id)["company"]
        self.set_up_company(company)
        self.env = self.env(
            context=dict(self.env.context, allowed_company_ids=company.ids)
        )
        bill = self.book(
            lines=[(100, "2025-01-01", "2025-07-31", {})],
            company_id=company.id,
        )
        rows = self.env["pan.deferral.line"].search([("origin_move_id", "=", bill.id)])
        self.assertEqual(rows.mapped("amount"), [14, 15, 14, 14, 14, 15, 14])

    def test_tax_that_is_a_cost(self):
        """Half of the 21% cannot be deducted: that half goes along with the line."""
        tax = self.env["account.tax"].create(
            {
                "name": "21% half",
                "amount": 21,
                "type_tax_use": "purchase",
                "invoice_repartition_line_ids": [
                    Command.create({"repartition_type": "base"}),
                    Command.create({"repartition_type": "tax", "factor_percent": 50}),
                    Command.create(
                        {
                            "repartition_type": "tax",
                            "factor_percent": 50,
                            "account_id": self.company_data[
                                "default_account_tax_purchase"
                            ].id,
                        }
                    ),
                ],
                "refund_repartition_line_ids": [
                    Command.create({"repartition_type": "base"}),
                    Command.create({"repartition_type": "tax", "factor_percent": 50}),
                    Command.create(
                        {
                            "repartition_type": "tax",
                            "factor_percent": 50,
                            "account_id": self.company_data[
                                "default_account_tax_purchase"
                            ].id,
                        }
                    ),
                ],
            }
        )
        with_tax = {"tax_ids": [Command.set(tax.ids)]}
        bill = self.book(lines=[(1200, "2025-01-01", "2025-12-31", with_tax)])
        # 1200 + 126
        self.check(
            self.expense,
            self.prepaid,
            {"2025-01-31": (110.5, 1215.5), "2025-12-31": (1326, 0)},
        )
        self.assertFalse(bill.pan_deferral_entry_ids.line_ids.tax_ids)
        self.assertFalse(bill.pan_deferral_entry_ids.line_ids.tax_tag_ids)
        bill._reverse_moves(
            [{"date": date(2025, 3, 1), "invoice_date": date(2025, 3, 1)}], cancel=True
        )
        self.check(self.expense, self.prepaid, {"2025-03-31": (0, 0)})

    def test_reset_to_draft_and_post_again(self):
        bill = self.book(lines=[(1200, "2025-01-01", "2025-12-31", {})])
        entries = bill.pan_deferral_entry_ids
        bill.button_draft()
        self.assertFalse(entries.exists())
        bill.invoice_line_ids.end_date = "2025-06-30"
        bill.action_post()
        self.check(
            self.expense,
            self.prepaid,
            {"2025-01-31": (200, 1000), "2025-06-30": (1200, 0)},
        )

    def test_reset_to_draft_with_the_audit_trail(self):
        self.company.restrictive_audit_trail = True
        bill = self.book(
            day="2026-10-10", lines=[(1200, "2026-10-01", "2027-09-30", {})]
        )
        entries = bill.pan_deferral_entry_ids
        bill.button_draft()
        self.assertEqual(set(entries.exists().mapped("state")), {"cancel"})
        self.check(self.expense, self.prepaid, {"2030-01-01": (0, 0)})
        bill.action_post()
        self.check(self.expense, self.prepaid, {"2026-11-30": (200, 1000)})
        bill.button_draft()
        bill.button_cancel()
        self.check(self.expense, self.prepaid, {"2030-01-01": (0, 0)})

    def test_partial_payment_changes_nothing(self):
        bill = self.book(lines=[(1200, "2025-01-01", "2025-12-31", {})])
        self.env["account.payment.register"].with_context(
            active_model="account.move", active_ids=bill.ids
        ).create({"amount": 500, "payment_date": "2025-02-01"})._create_payments()
        self.assertEqual(bill.payment_state, "partial")
        self.check(self.expense, self.prepaid, {"2025-02-28": (200, 1000)})
        bill.button_draft()
        self.check(self.expense, self.prepaid, {"2025-12-31": (0, 0)})

    def test_lock_dates(self):
        """The bill is posted on the first open day, and its deferral starts there."""
        self.company.fiscalyear_lock_date = "2025-03-31"
        bill = self.book(
            day="2025-01-10",
            lines=[(1200, "2025-01-01", "2025-12-31", {})],
        )
        self.assertGreater(bill.date, date(2025, 3, 31))
        self.assertGreater(
            min(bill.pan_deferral_entry_ids.mapped("date")), date(2025, 3, 31)
        )
        self.check(
            self.expense,
            self.prepaid,
            {
                "2025-03-31": (0, 0),
                bill.date.replace(day=30): (400, 800),
                "2025-12-31": (1200, 0),
            },
        )
        self.company.fiscalyear_lock_date = "2025-06-30"
        with self.assertRaises(UserError):
            bill.button_draft()
        self.assertEqual(bill.pan_deferral_entry_count, 10)

    def test_no_account_yet(self):
        self.company.pan_deferred_expense_account_id = False
        bill = self.book(lines=[(1200, "2025-01-01", "2025-12-31", {})], post=False)
        admin = self.env.ref("base.group_system")
        self.env.user.group_ids += admin
        with self.assertRaises(RedirectWarning), self.cr.savepoint():
            bill.action_post()
        # Who cannot open the settings gets no button to them
        self.env.user.group_ids -= admin
        with (
            self.assertRaisesRegex(UserError, "Ask your administrator"),
            self.cr.savepoint(),
        ):
            bill.action_post()
        self.book(lines=[(1200, False, False, {})])

    def test_two_companies(self):
        other = self.setup_other_company()["company"]
        self.set_up_company(other)
        other.pan_deferral_method = "day"
        self.book(lines=[(1200, "2025-01-01", "2025-12-31", {})])
        theirs = (
            self.env["account.move"]
            .with_company(other)
            .create(
                {
                    "move_type": "in_invoice",
                    "partner_id": self.partner_a.id,
                    "invoice_date": "2025-01-10",
                    "date": "2025-01-10",
                    "invoice_line_ids": [
                        Command.create(
                            {
                                "name": "x",
                                "price_unit": 365,
                                "start_date": "2025-01-01",
                                "end_date": "2025-12-31",
                                "tax_ids": [Command.clear()],
                            }
                        )
                    ],
                }
            )
        )
        theirs.action_post()
        self.assertEqual(theirs.pan_deferral_entry_ids.company_id, other)
        account = other.pan_deferred_expense_account_id
        self.assertEqual(self.balance(account, "2025-01-31", other), 334)
        self.assertEqual(self.balance(self.prepaid, "2025-01-31"), 1100)
        # each sees its own
        user = new_test_user(
            self.env,
            login="only_here",
            groups="account.group_account_readonly",
            company_id=self.company.id,
            company_ids=[Command.set(self.company.ids)],
        )
        rows = self.env["pan.deferral.line"].with_user(user).search([])
        self.assertEqual(rows.company_id, self.company)

    def test_branch(self):
        """A branch without settings of its own books on the accounts of its parent."""
        branch = self.env["res.company"].create(
            {"name": "Branch", "parent_id": self.company.id}
        )
        self.env.user.company_ids += branch
        self.cr.precommit.run()  # Odoo gives a branch the chart of its parent there
        self.env = self.env(
            context=dict(self.env.context, allowed_company_ids=branch.ids)
        )
        bill = self.book(
            lines=[(1200, "2025-01-01", "2025-12-31", {"account_id": self.expense.id})],
            company_id=branch.id,
        )
        self.assertEqual(bill.company_id, branch)
        self.assertEqual(bill.pan_deferral_entry_ids.company_id, branch)
        self.assertEqual(self.balance(self.prepaid, "2025-03-31", branch), 900)
        settings = self.env["res.config.settings"].create({"company_id": branch.id})
        self.assertEqual(settings.pan_deferred_expense_account_id, self.prepaid)

    def test_who_may_only_invoice(self):
        user = new_test_user(
            self.env,
            login="clerk",
            groups="base.group_user,account.group_account_invoice",
            company_id=self.company.id,
            company_ids=[Command.set(self.company.ids)],
        )
        bill = self.book(
            lines=[(1200, "2025-01-01", "2025-12-31", {})], post=False
        ).with_user(user)
        bill.action_post()
        self.assertEqual(bill.pan_deferral_entry_count, 13)
        bill.button_draft()
        self.check(self.expense, self.prepaid, {"2025-12-31": (0, 0)})

    def test_analytic(self):
        plan = self.env["account.analytic.plan"].create({"name": "Plan"})
        account = self.env["account.analytic.account"].create(
            {"name": "Project", "plan_id": plan.id}
        )
        analytic = {"analytic_distribution": {str(account.id): 100}}
        self.book(lines=[(1200, "2025-01-01", "2025-12-31", analytic)])
        lines = self.env["account.analytic.line"].search(
            [("auto_account_id", "=", account.id), ("date", "<=", "2025-03-31")]
        )
        self.assertAlmostEqual(sum(lines.mapped("amount")), -300)

    def test_private_part(self):
        """A quarter is private: Odoo takes that off at once, so it is not deferred."""
        self.company_data[
            "default_journal_purchase"
        ].non_deductible_account_id = self.env["account.account"].create(
            {"name": "Private", "code": "699009", "account_type": "expense"}
        )
        self.book(lines=[(1200, "2025-01-01", "2025-12-31", {"deductible_amount": 75})])
        self.check(
            self.expense,
            self.prepaid,
            {"2025-01-10": (0, 900), "2025-01-31": (75, 825), "2025-12-31": (900, 0)},
        )

    def test_recurring_invoice(self):
        """Every month an invoice for that month and the next"""
        with freeze_time("2026-10-31"):
            invoice = self.book(
                "out_invoice",
                "2026-10-31",
                [(200, "2026-10-01", "2026-11-30", {})],
                auto_post="monthly",
            )
        following = self.env["account.move"].search(
            [
                ("auto_post_origin_id", "=", invoice.id),
                ("id", "!=", invoice.id),
            ]
        )
        self.assertEqual(len(following), 1)
        line = following.invoice_line_ids
        self.assertEqual(
            (line.start_date, line.end_date), (date(2026, 11, 1), date(2026, 12, 31))
        )

    def test_grouped_by_hand(self):
        """The grouped way gives the same figures at every month end as an entry each."""
        lines = [
            (1200, "2025-01-01", "2025-12-31", {}),
            (600, "2025-01-01", "2025-12-31", {}),
            (600, "2025-03-01", "2025-05-31", {}),
        ]
        self.book(lines=lines)
        ends = ["2025-01-31", "2025-02-28", "2025-03-31", "2025-04-30"]
        each = {
            day: (self.balance(self.expense, day), self.balance(self.prepaid, day))
            for day in ends
        }
        self.assertEqual(each["2025-01-31"], (150, 2250))
        self.env["account.move"].search(
            [("move_type", "=", "in_invoice"), ("company_id", "=", self.company.id)]
        ).button_draft()
        self.company.pan_deferral_generate = "manual"
        bill = self.book(lines=lines)
        self.assertFalse(bill.pan_deferral_entry_ids)
        self.assertEqual(self.balance(self.expense, "2025-01-31"), 2400)
        for day in ends:
            self.env["pan.deferral.cutoff"].create({"date": day}).generate()
        self.check(self.expense, self.prepaid, each)
        with self.assertRaises(UserError):
            self.env["pan.deferral.cutoff"].create({"date": ends[0]}).generate()
        # taken back, the reversal goes along
        entry = self.env["account.move"].search(
            [("pan_deferral_cutoff", "=", True), ("date", "=", ends[0])]
        )
        entry.button_draft()
        self.assertEqual(self.balance(self.expense, "2025-02-01"), 2400)

    def test_on_the_form(self):
        with Form(
            self.env["account.move"].with_context(default_move_type="in_invoice")
        ) as form:
            form.partner_id = self.partner_a
            form.invoice_date = fields.Date.to_date("2026-12-01")
            with form.invoice_line_ids.new() as line:
                line.name = "Insurance"
                line.price_unit = 120
                line.start_date = fields.Date.to_date("2026-12-01")
                line.end_date = fields.Date.to_date("2027-11-30")
        bill = form.record
        bill.action_post()
        self.assertEqual(bill.pan_deferral_entry_count, 13)

    # --- What a review found -----------------------------------------------------------

    YEAR = (1200, "2025-01-01", "2025-12-31", {})

    def cutoff(self, day, **vals):
        wizard = self.env["pan.deferral.cutoff"].create({"date": day, **vals})
        action = wizard.generate()
        entries = self.env["account.move"].search(action["domain"])
        return entries.filtered("pan_deferral_cutoff")

    def test_not_the_last_number(self):
        """Who may only invoice takes a bill back after another one was posted"""
        first = self.book(lines=[self.YEAR])
        self.book(lines=[self.YEAR])
        for number, group in enumerate(("invoice", "user")):
            user = new_test_user(
                self.env,
                f"deferral_{number}",
                f"account.group_account_{group}",
                company_id=self.company.id,
            )
            first.with_user(user).button_draft()
            self.assertFalse(first.pan_deferral_entry_ids)
            self.assertEqual(self.balance(self.expense, "2025-01-31"), 100)
            first.with_user(user).action_post()
            self.assertEqual(self.balance(self.expense, "2025-01-31"), 200)

    def test_cutoff_posted_again(self):
        self.company.pan_deferral_generate = "manual"
        self.book(lines=[self.YEAR])
        entry = self.cutoff("2025-01-31")
        entry.button_draft()
        entry.action_post()
        self.assertEqual(self.balance(self.expense, "2025-01-31"), 100)
        self.assertEqual(self.balance(self.expense, "2025-02-01"), 1200)
        self.assertEqual(self.balance(self.prepaid, "2025-02-01"), 0)

    def test_cutoff_reversed(self):
        """With the button of the entry, on whatever day it proposes"""
        self.company.pan_deferral_generate = "manual"
        self.book(lines=[self.YEAR])
        days = ("2025-01-31", "2025-02-01", "2025-02-28", "2025-12-31")

        def read():
            return [self.balance(self.expense, day) for day in days]

        for trail in (False, True):
            self.company.restrictive_audit_trail = trail
            for day in ("2025-01-31", "2025-02-05"):
                entry = self.cutoff("2025-01-31")
                self.assertEqual(read(), [100, 1200, 1200, 1200])
                wizard = self.env["account.move.reversal"].create(
                    {
                        "move_ids": entry.ids,
                        "date": day,
                        "journal_id": entry.journal_id.id,
                    }
                )
                wizard.reverse_moves()
                back = wizard.new_move_ids
                if back.state == "draft":
                    back.action_post()
                self.assertEqual(read(), [1200] * 4)
                self.assertEqual(self.balance(self.prepaid, "2025-12-31"), 0)
                # Second thoughts: the cutoff counts again, once
                back.button_draft()
                self.assertEqual(read(), [100, 1200, 1200, 1200])
                back.action_post()
                self.assertEqual(read(), [1200] * 4)
                # The reversal is reversed: the cutoff counts, and is not made again
                again = back._reverse_moves([{"date": "2025-03-03"}])
                again.action_post()
                self.assertEqual(read(), [100, 1200, 1200, 1200])
                with self.assertRaisesRegex(UserError, "already"):
                    self.cutoff("2025-01-31")
                again.button_cancel()
                self.assertEqual(read(), [1200] * 4)
                half = entry._reverse_moves([{"date": entry.date}])
                half.line_ids.unlink()
                with (
                    self.assertRaisesRegex(UserError, "Reverse all"),
                    self.cr.savepoint(),
                ):
                    half._post(soft=False)
                half.button_cancel()

    def test_hashed_journal(self):
        """Nothing may be deleted: each reversal is on the day of its own entry"""
        self.company.pan_deferral_journal_id.restrict_mode_hash_table = True
        bill = self.book(
            day="2025-10-10", lines=[(1200, "2025-10-01", "2026-09-30", {})]
        )
        for _again in range(2):
            self.assertEqual(self.balance(self.expense, "2025-12-31"), 300)
            bill.button_draft()
            self.assertEqual(self.balance(self.expense, "2025-12-31"), 0)
            self.assertEqual(self.balance(self.prepaid, "2025-12-31"), 0)
            bill.action_post()

    def test_late_bill_after_the_cutoff(self):
        self.company.pan_deferral_generate = "manual"
        first = self.book(
            day="2025-12-01", lines=[(1200, "2025-12-01", "2026-11-30", {})]
        )
        entry = self.cutoff("2025-12-31")
        self.assertFalse(entry.activity_ids)
        late = [(1200, "2026-01-01", "2026-12-31", {})]
        for _twice in range(2):
            self.book(day="2025-12-20", lines=late)
        self.assertEqual(len(entry.activity_ids), 1)
        self.assertEqual(self.balance(self.expense, "2025-12-31"), 2500)
        self.cutoff("2025-12-31")
        self.assertFalse(entry.activity_ids)
        self.assertEqual(self.balance(self.expense, "2025-12-31"), 100)
        self.assertEqual(self.balance(self.expense, "2026-01-01"), 3600)
        with self.assertRaisesRegex(UserError, "already"):
            self.cutoff("2025-12-31")
        first.button_draft()
        self.assertEqual(self.balance(self.expense, "2025-12-31"), -1100)
        self.assertEqual(len(entry.activity_ids), 1)
        self.cutoff("2025-12-31")
        self.assertEqual(self.balance(self.expense, "2025-12-31"), 0)
        self.assertEqual(self.balance(self.prepaid, "2025-12-31"), 2400)

    def test_cutoff_of_a_branch(self):
        self.company.pan_deferral_generate = "manual"
        branch = self.env["res.company"].create(
            {"name": "Branch", "parent_id": self.company.id}
        )
        self.cr.precommit.run()
        self.env.user.company_ids += branch
        self.env["account.move"].with_company(branch).create(
            {
                "move_type": "in_invoice",
                "company_id": branch.id,
                "partner_id": self.partner_a.id,
                "invoice_date": "2025-01-10",
                "date": "2025-01-10",
                "invoice_line_ids": [
                    Command.create(
                        {
                            "name": "A year",
                            "price_unit": 1200,
                            "account_id": self.expense.id,
                            "start_date": "2025-01-01",
                            "end_date": "2025-12-31",
                            "tax_ids": [Command.clear()],
                        }
                    )
                ],
            }
        ).action_post()
        self.book(lines=[self.YEAR])
        with self.assertRaisesRegex(UserError, "Select .*Branch"):
            self.env["pan.deferral.cutoff"].with_context(
                allowed_company_ids=self.company.ids
            ).create({"date": "2025-01-31"}).generate()
        both = (self.company + branch).ids
        self.env = self.env(context={**self.env.context, "allowed_company_ids": both})
        entries = self.cutoff("2025-01-31", company_id=self.company.id)
        self.assertEqual(entries.company_id, self.company + branch)
        for company in self.company + branch:
            items = self.env["account.move.line"].search(
                [
                    ("company_id", "=", company.id),
                    ("account_id", "=", self.expense.id),
                    ("date", "<=", "2025-01-31"),
                    ("parent_state", "=", "posted"),
                ]
            )
            self.assertEqual(sum(items.mapped("balance")), 100)

    def test_settings_refuse_the_wrong_kind(self):
        with self.assertRaises(ValidationError), self.cr.savepoint():
            self.company.pan_deferral_journal_id = self.company_data[
                "default_journal_sale"
            ]
        with self.assertRaises(ValidationError), self.cr.savepoint():
            self.company.pan_deferred_revenue_account_id = self.revenue
        fields_get = self.env["res.config.settings"].fields_get(
            ["pan_deferral_journal_id"], ["domain"]
        )
        self.assertIn("general", str(fields_get["pan_deferral_journal_id"]["domain"]))

    def test_accounts_of_the_chart(self):
        """An account for something else is not taken: then the first invoice asks"""
        other = self.setup_other_company(name="Other")["company"]
        Account = self.env["account.account"].with_company(other)
        mine = Account._check_company_domain(other)
        kinds = ("asset_prepayments", "asset_current", "liability_current")
        for account in Account.search([*mine, ("account_type", "in", kinds)]):
            account.name = "Something"
        wrong = Account.create(
            [
                {"name": name, "code": code, "account_type": kind}
                for name, code, kind in (
                    ("Prepaid rentals", "177701", "asset_prepayments"),
                    ("Deferred income tax", "277701", "liability_current"),
                )
            ]
        )
        names = "pan_deferred_expense_account_id", "pan_deferred_revenue_account_id"
        other.write(dict.fromkeys(names, False))
        other._pan_set_deferral_accounts()
        self.assertFalse(other[names[0]] | other[names[1]])
        wrong[0].name, wrong[1].name = "Prepaid expenses", "Deferred income"
        other._pan_set_deferral_accounts()
        self.assertEqual(other[names[0]] + other[names[1]], wrong)

    def test_away_and_back(self):
        """Uninstalled and installed again, an old bill still knows its entries"""
        bill, second = (self.book(lines=[self.YEAR]) for _number in range(2))
        entries, rows = bill.pan_deferral_entry_ids, len(self.rows(bill))
        own = self.prepaid.copy({"code": "PREP1"})
        self.company.write(
            {
                "pan_deferral_generate": "manual",
                "pan_deferral_method": "day",
                "pan_deferred_expense_account_id": own.id,
            }
        )
        hooks.uninstall_hook(self.env)
        self.company.write(
            {
                "pan_deferral_generate": "post",
                "pan_deferral_method": "month",
                "pan_deferred_expense_account_id": False,
            }
        )
        self.env.flush_all()
        self.env.cr.execute("UPDATE account_move SET pan_deferral_origin_id = NULL")
        self.env.cr.execute("DELETE FROM pan_deferral_line")
        self.env.invalidate_all()
        second.button_draft()  # nobody takes its entries back now
        hooks.post_init_hook(self.env(su=True))  # as an installation is
        self.assertEqual(self.company.pan_deferral_generate, "manual")
        self.assertEqual(self.company.pan_deferral_method, "day")
        self.assertEqual(self.company.pan_deferred_expense_account_id, own)
        self.assertEqual(bill.pan_deferral_entry_ids, entries)
        self.assertEqual(len(self.rows(bill)), rows)
        self.assertFalse(second.pan_deferral_entry_ids)
        self.assertEqual(self.balance(self.expense, "2025-01-31"), 100)
        bill.button_draft()
        self.assertFalse(entries.exists())
        self.assertFalse(
            self.env["ir.config_parameter"].get_param("pan_accounting_deferral.kept")
        )

    def rows(self, bill):
        return self.env["pan.deferral.line"].search([("origin_move_id", "=", bill.id)])

    def test_two_cutoffs_at_once(self):
        """The other one generates it while this one waits"""
        self.company.pan_deferral_generate = "manual"
        self.book(lines=[self.YEAR])
        waited = []

        def other_was_first(companies):
            waited.append(companies)
            if len(waited) == 1:
                self.cutoff("2025-01-31")
            wait_for(companies)

        with (
            patch.object(pan_deferral_cutoff, "wait_for", other_was_first),
            self.assertRaisesRegex(UserError, "of this month already"),
        ):
            self.cutoff("2025-01-31")
        self.assertEqual(waited, [self.company, self.company])
        self.assertEqual(self.balance(self.prepaid, "2025-01-31"), 1100)
        self.assertEqual(self.balance(self.prepaid, "2025-02-01"), 0)

    def test_origin_not_by_hand(self):
        bill = self.book(lines=[self.YEAR])
        user = new_test_user(self.env, "deferral_hand", "account.group_account_user")
        entry = bill.pan_deferral_entry_ids[0].with_user(user)
        with self.assertRaisesRegex(UserError, "with the buttons only"):
            entry.pan_deferral_origin_id = False

    def test_what_is_not_an_entry_of_the_bill_stays(self):
        """An invoice, and an entry of another company, with a link from before"""
        bill = self.book(lines=[self.YEAR])
        invoice = self.init_invoice("out_invoice", amounts=[100], post=True)
        invoice.sudo().pan_deferral_origin_id = bill
        other = self.setup_other_company(name="Other")
        entry = self.init_invoice(
            "out_invoice", amounts=[7], post=True, company=other["company"]
        )
        with self.assertRaises(UserError):
            entry.sudo().pan_deferral_origin_id = bill
        self.env.cr.execute(
            "UPDATE account_move SET pan_deferral_origin_id = %s, move_type = 'entry'"
            " WHERE id = %s",
            [bill.id, entry.id],
        )
        self.env.invalidate_all()
        bill.button_draft()
        for move in (invoice, entry):
            self.assertEqual(move.state, "posted")
            self.assertFalse(move.reversal_move_ids)
        self.assertEqual(self.balance(self.prepaid, "2099-12-31"), 0)

    def test_cutoff_is_of_the_user(self):
        user = new_test_user(self.env, "deferral_mine", "account.group_account_user")
        self.company.pan_deferral_generate = "manual"
        self.book(lines=[self.YEAR])
        Cutoff = self.env["pan.deferral.cutoff"].with_user(user)
        action = Cutoff.create({"date": "2025-01-31"}).generate()
        made = self.env["account.move"].search(action["domain"])
        self.assertTrue(any(made.mapped("pan_deferral_cutoff")))
        self.assertEqual(set(made.mapped("state")), {"posted"})
        self.assertEqual(made.create_uid, user)
