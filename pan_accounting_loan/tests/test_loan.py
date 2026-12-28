# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""The balances of a loan on any day, straight from the journal items, against the
schedule as a person reads it: due after more than a year, due within a year, and paid."""

from datetime import date, timedelta

from dateutil.relativedelta import relativedelta
from freezegun import freeze_time

from odoo import Command, fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, new_test_user, tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.addons.pan_accounting_loan.hooks import uninstall_hook


@tagged("post_install", "-at_install")
@freeze_time("2026-12-20")
class TestLoan(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        cls.long, cls.short, cls.interest = cls.set_up_accounts(cls.company)

    @classmethod
    def set_up_accounts(cls, company, reconcile=True):
        Account = cls.env["account.account"].with_company(company)
        return Account.create(
            [
                {
                    "name": "Loan",
                    "code": "290001",
                    "account_type": "liability_non_current",
                },
                {
                    "name": "Loan, this year",
                    "code": "290002",
                    "account_type": "liability_current",
                    "reconcile": reconcile,
                },
                {"name": "Interest", "code": "690001", "account_type": "expense"},
            ]
        )

    def test_amounts_have_their_currency(self):
        view = self.env["pan.loan"].get_view(view_type="form")
        self.assertIn("currency_id", view["models"]["pan.loan"])

    def loan(
        self, amount=24000, day="2025-01-15", confirm=False, company=None, **compute
    ):
        company = company or self.company
        Loan = self.env["pan.loan"].with_company(company)
        loan = Loan.create(
            {
                "name": "Van",
                "amount": amount,
                "date": day,
                "company_id": company.id,
                "long_term_account_id": self.long.id,
                "short_term_account_id": self.short.id,
                "interest_account_id": self.interest.id,
            }
        )
        self.compute(loan, **compute)
        if confirm:
            loan.action_confirm()
        return loan

    def compute(self, loan, **vals):
        vals = {"count": 24, "interest_rate": 6, **vals}
        wizard = self.env["pan.loan.compute"].create({"loan_id": loan.id, **vals})
        wizard.action_compute()

    def balance(self, account, day, company=None):
        self.env.flush_all()
        self.env.cr.execute(
            """SELECT COALESCE(SUM(balance), 0) FROM account_move_line
               WHERE account_id = %s AND date <= %s AND company_id = %s
                 AND parent_state != 'cancel'""",
            (account.id, day, (company or self.company).id),
        )
        return float(self.env.cr.fetchone()[0])

    def check(self, schedule, start, company=None, extra_days=()):
        """schedule: [(date, principal, interest)], as the person who took the loan knows
        it. On every day around a payment: what is due after more than twelve months, what
        is due within twelve months plus the payments to be made, and the interest."""
        year = relativedelta(months=12)
        days = {start, *extra_days}
        for day, _principal, _interest in schedule:
            days |= {
                day - timedelta(days=1),
                day,
                day - year,
                day - year - timedelta(1),
            }
        for day in sorted(day for day in days if day >= start):
            later = sum(p for due, p, _i in schedule if due - year > day)
            within = sum(p for due, p, _i in schedule if due - year <= day < due)
            to_pay = sum(p + i for due, p, i in schedule if due <= day)
            cost = sum(i for due, _p, i in schedule if due <= day)
            for account, amount in (
                (self.long, sum(p for _d, p, _i in schedule) - later),
                (self.short, -within - to_pay),
                (self.interest, cost),
            ):
                self.assertAlmostEqual(
                    self.balance(account, day, company), amount, 2, (day, account.name)
                )

    def read(self, loan):
        return [(line.date, line.principal, line.interest) for line in loan.line_ids]

    # ---------------------------------------------------------------------------------

    def test_schedule_and_entries(self):
        loan = self.loan(confirm=True)
        # 24000 over 24 months at 6%: 1063.69 a month, 120 interest in the first one
        self.assertEqual(self.read(loan)[0], (date(2025, 2, 15), 943.69, 120.0))
        self.assertEqual(self.read(loan)[-1][0], date(2027, 1, 15))
        self.check(self.read(loan), date(2025, 1, 15))
        self.assertEqual(loan.state, "running")
        self.assertAlmostEqual(loan.outstanding, self.read(loan)[-1][1], 2)
        # What is ahead waits for its day
        states = loan.line_ids.mapped("move_id.state")
        self.assertEqual(states, ["posted"] * 23 + ["draft"])
        self.assertEqual(loan.line_ids[-1].move_id.auto_post, "at_date")
        self.assertEqual(set(loan.line_ids[:-1].mapped("move_state")), {"posted"})
        with freeze_time("2027-01-15"):
            loan.line_ids[-1].move_id._post()
        self.assertEqual(loan.state, "closed")

    def test_linear_quarterly_and_yearly_bullet(self):
        loan = self.loan(
            20000, "2024-07-01", True, method="linear", months="3", count=20
        )
        self.check(self.read(loan), date(2024, 7, 1))
        self.assertEqual(self.balance(self.long, "2024-07-01"), 4000)
        loan.action_cancel()
        self.assertEqual(self.balance(self.long, "2040-01-01"), 0)
        self.assertEqual(self.balance(self.short, "2040-01-01"), 0)
        bullet = self.loan(
            50000, "2024-07-01", True, method="bullet", months="12", count=5
        )
        self.check(self.read(bullet), date(2024, 7, 1))
        # Fiscal year to 30 June: all of it is long until a year before the end
        self.assertEqual(self.balance(self.long, "2028-06-30"), 0)
        self.assertEqual(self.balance(self.long, "2028-07-01"), 50000)

    def test_leap_day_and_month_end(self):
        loan = self.loan(
            6000,
            "2023-01-31",
            True,
            count=30,
            first_date="2023-02-28",
            end_of_month=True,
        )
        self.assertIn(date(2024, 2, 29), loan.line_ids.mapped("date"))
        self.check(self.read(loan), date(2023, 1, 31))

    def test_loan_that_runs_already(self):
        """What was before stays out of the books"""
        loan = self.loan()
        with Form(loan) as form:
            form.entries_from = "2026-01-01"
        loan.action_confirm()
        ahead = [row for row in self.read(loan) if row[0] >= date(2026, 1, 1)]
        self.check(ahead, date(2026, 1, 1))
        self.assertEqual(self.balance(self.short, "2025-12-31"), 0)
        self.assertEqual(min(loan.move_ids.mapped("date")), date(2026, 1, 1))

    def test_locked_period(self):
        self.company.fiscalyear_lock_date = "2025-12-31"
        loan = self.loan()
        with self.assertRaisesRegex(UserError, "01/01/2026"):
            loan.action_confirm()
        loan.entries_from = "2026-01-01"
        loan.action_confirm()
        ahead = [row for row in self.read(loan) if row[0] >= date(2026, 1, 1)]
        self.check(ahead, date(2026, 1, 1))

    def test_change_after_lock(self):
        """A longer loan, agreed after the year was closed: what was known before today
        stays, and from today on the books say the new schedule."""
        loan = self.loan(12000, "2025-07-01", True, method="linear", count=24)
        history = ("2026-06-30", "2026-07-01", "2026-11-30")
        before = [self.balance(self.long, day) for day in history]
        loan.line_ids.filtered(
            lambda line: line.date >= date(2026, 12, 1)
        ).move_id.filtered(lambda move: move.state == "posted").button_draft()
        self.company.fiscalyear_lock_date = "2026-06-30"
        self.compute(
            loan, method="linear", count=48, first_date="2027-01-01", interest_rate=6
        )
        self.assertEqual([self.balance(self.long, day) for day in history], before)
        rows = self.read(loan)
        for day in ("2026-12-20", "2026-12-31", "2027-06-15", "2030-12-01"):
            day = fields.Date.to_date(day)
            later = sum(p for due, p, _i in rows if due - relativedelta(years=1) > day)
            self.assertAlmostEqual(self.balance(self.long, day), 12000 - later, 2)

    def test_variable_interest(self):
        """Another rate from the next payment: the posted ones stay"""
        loan = self.loan(12000, "2026-01-15", True, count=36)
        before = [row for row in self.read(loan) if row[0] <= date(2026, 12, 20)]
        moves = loan.line_ids.filtered("is_booked").move_id
        history = [date(2026, 1, 15), date(2026, 6, 30), date(2026, 12, 19)]
        known = [self.balance(self.long, day) for day in history]
        self.compute(loan, interest_rate=9, count=25)
        self.assertEqual([self.balance(self.long, day) for day in history], known)
        rows = self.read(loan)
        self.assertEqual(rows[: len(before)], before)
        self.assertEqual(loan.line_ids.filtered("is_booked").move_id, moves)
        owed = 12000 - sum(p for _d, p, _i in before)
        self.assertAlmostEqual(rows[len(before)][2], round(owed * 0.09 / 12, 2), 2)
        self.check(rows, date(2026, 12, 20))

    def test_extra_repayment(self):
        """By hand, on the screen: 3000 extra, and three payments less"""
        loan = self.loan(12000, "2026-01-15", True, method="linear", count=12)
        with Form(loan) as form, form.line_ids.edit(11) as line:
            line.date = "2026-12-28"
        self.check(self.read(loan), date(2026, 1, 15))
        with self.assertRaisesRegex(UserError, "principal of the schedule"):
            loan.line_ids[-1].principal = 5
        with self.assertRaisesRegex(UserError, "posted"):
            loan.line_ids[0].interest = 5
        with self.assertRaisesRegex(UserError, "posted"):
            loan.line_ids[0].unlink()

    def test_repay_early(self):
        loan = self.loan(confirm=True)
        paid = [row for row in self.read(loan) if row[0] <= date(2026, 6, 30)]
        booked = loan.line_ids.filtered(lambda line: line.date > date(2026, 6, 30))
        wizard = self.env["pan.loan.repay"].create(
            {"loan_id": loan.id, "date": "2026-06-30", "interest": 55}
        )
        # One that the bank has paid is not taken back
        payment = booked[1].payment_item_id
        bank = self.env["account.move"].create(
            {
                "date": booked[1].date,
                "line_ids": [
                    Command.create(
                        {"account_id": self.short.id, "balance": -payment.balance}
                    ),
                    Command.create(
                        {"account_id": self.interest.id, "balance": payment.balance}
                    ),
                ],
            }
        )
        bank.action_post()
        (bank.line_ids + payment).filtered(
            lambda item: item.account_id == self.short
        ).reconcile()
        with self.assertRaisesRegex(UserError, "matched with the bank"):
            wizard.action_repay()
        self.assertTrue(booked[0].is_booked)
        bank.button_draft()
        bank.unlink()
        rest = 24000 - sum(p for _d, p, _i in paid)
        self.assertAlmostEqual(wizard.principal, rest, 2)
        wizard.action_repay()
        self.assertEqual(self.read(loan), [*paid, (date(2026, 6, 30), rest, 55.0)])
        self.assertEqual(loan.state, "closed")
        self.assertAlmostEqual(self.balance(self.long, "2026-06-30"), 24000, 2)
        # The books knew nothing of it before that day
        total = -sum(p + i for _d, p, i in self.read(loan))
        self.assertAlmostEqual(self.balance(self.short, "2026-06-30"), total, 2)

    def test_payment_from_the_bank(self):
        """The payment of a month is one open item, for a part or whole"""
        loan = self.loan(12000, "2026-01-15", True, count=12)
        line = loan.line_ids[0]
        item = line.payment_item_id
        self.assertAlmostEqual(item.balance, -line.payment, 2)
        self.assertAlmostEqual(item.amount_residual, -line.payment, 2)
        open_items = loan.move_ids.filtered(
            lambda move: move.state == "posted"
        ).line_ids.filtered(lambda i: i.account_id == self.short and not i.reconciled)
        due = loan.line_ids.filtered(lambda line: line.date <= date(2026, 12, 20))
        self.assertLessEqual(due.payment_item_id, open_items)
        bank = self.company_data["default_journal_bank"].default_account_id
        for amount, residual in ((500, line.payment - 500), (line.payment - 500, 0)):
            entry = self.env["account.move"].create(
                {
                    "date": "2026-02-16",
                    "line_ids": [
                        Command.create(
                            {"account_id": self.short.id, "balance": amount}
                        ),
                        Command.create({"account_id": bank.id, "balance": -amount}),
                    ],
                }
            )
            entry.action_post()
            (entry.line_ids[0] + item).reconcile()
            self.assertAlmostEqual(-item.amount_residual, residual, 2)

    def test_account_without_matching(self):
        """The loan switches it on: without it the bank payment finds nothing"""
        self.short.reconcile = False
        loan = self.loan(confirm=True)
        self.assertTrue(self.short.reconcile)
        self.check(self.read(loan), date(2025, 1, 15))

    def test_back_to_draft_and_again(self):
        for trail in (False, True):
            self.company.restrictive_audit_trail = trail
            loan = self.loan(confirm=True)
            rows = self.read(loan)
            loan.action_draft()
            for account in (self.long, self.short, self.interest):
                self.assertEqual(self.balance(account, "2040-01-01"), 0)
            self.assertFalse(loan.line_ids.move_id)
            loan.amount = 24000
            loan.action_confirm()
            self.check(rows, date(2025, 1, 15))
            loan.action_cancel()
            loan.unlink()

    def test_cancel_after_lock(self):
        """The closed year stays, and the first open day takes it back"""
        loan = self.loan(confirm=True)
        before = self.balance(self.long, "2025-12-31")
        self.company.fiscalyear_lock_date = "2025-12-31"
        loan.action_cancel()
        self.assertEqual(self.balance(self.long, "2025-12-31"), before)
        for account in (self.long, self.short, self.interest):
            self.assertAlmostEqual(self.balance(account, "2040-01-01"), 0, 2)

    def test_reversed_entry(self):
        """A reversed payment is open again, and is made anew with the next change"""
        loan = self.loan(12000, "2026-01-15", True, count=11)
        self.assertEqual(loan.state, "closed")
        line = loan.line_ids[-1]
        line.move_id._reverse_moves([{"date": line.date}], cancel=True)
        self.assertFalse(line.is_booked)
        self.assertEqual(loan.state, "running")
        line.interest += 10
        self.assertTrue(line.is_booked)
        self.check(self.read(loan), date(2026, 1, 15))

    def test_refusals(self):
        loan = self.loan(confirm=True)
        with self.assertRaisesRegex(UserError, "not a draft"):
            loan.action_confirm()
        with self.assertRaisesRegex(UserError, "back to draft"):
            loan.amount = 5
        with self.assertRaisesRegex(UserError, "Cancel"):
            loan.unlink()
        loan.write({"amount": 24000, "date": "2025-01-15", "name": "Truck"})
        copy = loan.copy()
        self.assertEqual((copy.state, len(copy.line_ids)), ("draft", 24))
        self.assertFalse(copy.move_ids or copy.line_ids.move_id)
        copy.line_ids.unlink()
        with self.assertRaisesRegex(UserError, "no schedule"):
            copy.action_confirm()
        copy.interest_account_id = False
        with self.assertRaisesRegex(UserError, "Fill in first"):
            copy.action_confirm()
        self.compute(copy)
        copy.interest_account_id = self.interest
        copy.line_ids[0].principal += 1
        with self.assertRaisesRegex(UserError, "principal of the schedule"):
            copy.action_confirm()

    def test_two_companies(self):
        """Each its own books, currency and fiscal year"""
        mine = self.loan(confirm=True)
        other = self.setup_other_company(name="Other")["company"]
        other.write({"fiscalyear_last_month": "6", "fiscalyear_last_day": 30})
        other.currency_id = self.setup_other_currency("CHF", rounding=0.05)
        accounts = self.long, self.short, self.interest
        self.long, self.short, self.interest = self.set_up_accounts(other)
        loan = self.loan(9999.95, "2025-03-31", True, other, count=18)
        self.assertEqual(loan.move_ids.company_id, other)
        self.assertEqual(loan.move_ids.line_ids.currency_id, other.currency_id)
        for line in loan.line_ids:
            self.assertAlmostEqual(line.interest * 20 % 1 % 1, 0, 6)
        self.check(self.read(loan), date(2025, 3, 31), other)
        self.long, self.short, self.interest = accounts
        self.check(self.read(mine), date(2025, 1, 15))

    def test_branch(self):
        branch = self.env["res.company"].create(
            {"name": "Branch", "parent_id": self.company.id}
        )
        self.cr.precommit.run()
        self.env.user.company_ids += branch
        self.env = self.env(
            context={
                **self.env.context,
                "allowed_company_ids": [branch.id, self.company.id],
            }
        )
        loan = self.loan(company=branch, confirm=True)
        self.assertEqual(loan.move_ids.company_id, branch)
        self.check(self.read(loan), date(2025, 1, 15), branch)

    def test_roles(self):
        loan = self.loan(confirm=True)
        reader = new_test_user(
            self.env,
            "loan_reader",
            "account.group_account_readonly",
            company_id=self.company.id,
        )
        keeper = new_test_user(
            self.env,
            "loan_keeper",
            "account.group_account_user",
            company_id=self.company.id,
        )
        seller = new_test_user(
            self.env,
            "loan_seller",
            "account.group_account_invoice",
            company_id=self.company.id,
        )
        self.assertEqual(loan.with_user(reader).name, "Van")
        with self.assertRaises(AccessError):
            loan.with_user(reader).name = "Mine"
        with self.assertRaises(AccessError):
            loan.with_user(seller).read(["name"])
        with Form(loan.move_ids[0].with_user(seller)) as form:
            self.assertTrue(form.date)
        loan.with_user(keeper).action_draft()
        loan.with_user(keeper).action_confirm()
        self.check(self.read(loan), date(2025, 1, 15))

    def test_form(self):
        """As a person does it: a new loan, the schedule computed, confirmed"""
        with Form(self.env["pan.loan"]) as form:
            form.name = "Truck"
            form.amount = 12000
            form.date = "2026-06-01"
            form.long_term_account_id = self.long
            form.short_term_account_id = self.short
            form.interest_account_id = self.interest
        loan = form.record
        wizard = Form(
            self.env["pan.loan.compute"].with_context(default_loan_id=loan.id)
        )
        self.assertEqual((wizard.count, str(wizard.first_date)), (12, "2026-07-01"))
        wizard.interest_rate = 6
        wizard.save().action_compute()
        loan.action_confirm()
        self.check(self.read(loan), date(2026, 6, 1))
        with Form(self.env["pan.loan"]) as form:
            self.assertEqual(form.long_term_account_id, self.long)
            form.name = "Next"
            form.amount = 1

    # --- What a review found -----------------------------------------------------------

    def clean(self, *accounts):
        for account in accounts or (self.long, self.short, self.interest):
            self.assertAlmostEqual(self.balance(account, "2099-01-01"), 0, 2)

    def keeper(self):
        return new_test_user(
            self.env,
            "loan_keeper_two",
            "account.group_account_user",
            company_id=self.company.id,
        )

    def test_bookkeeper_between_other_entries(self):
        """Other entries got a later number: a bookkeeper still takes the loan back, and
        corrects one payment"""
        loan = self.loan(confirm=True)
        bank = self.company_data["default_account_expense"]
        for day in ("2025-05-31", "2026-11-30"):
            self.env["account.move"].create(
                {
                    "date": day,
                    "journal_id": loan.journal_id.id,
                    "line_ids": [
                        Command.create({"account_id": bank.id, "balance": 5}),
                        Command.create({"account_id": bank.id, "balance": -5}),
                    ],
                }
            ).action_post()
        loan = loan.with_user(self.keeper())
        payment = loan.line_ids[3]
        payment.move_id.button_draft()
        payment.interest = 77
        self.assertTrue(payment.is_booked)
        self.check(self.read(loan), date(2025, 1, 15))
        loan.action_draft()
        self.clean()
        loan.action_confirm()
        self.check(self.read(loan), date(2025, 1, 15))

    def test_reversal_that_is_not_posted(self):
        for state in ("draft", "cancel"):
            loan = self.loan(confirm=True)
            reversal = loan.line_ids[3].move_id._reverse_moves(
                [{"date": fields.Date.to_date("2027-05-01")}]
            )
            if state == "cancel":
                reversal.button_cancel()
            self.assertEqual(reversal.state, state)
            loan.action_cancel()
            self.clean()

    def test_draft_in_a_locked_year(self):
        loan = self.loan(confirm=True)
        loan.line_ids[3].move_id.button_draft()
        self.company.fiscalyear_lock_date = "2025-12-31"
        loan.action_cancel()
        self.clean()

    def test_repay_early_leaves_last_year(self):
        loan = self.loan(60000, confirm=True, count=60, method="linear")
        rows = self.read(loan)
        ends = ("2025-12-31", "2026-06-30", "2026-12-19")
        before = [self.balance(self.long, day) for day in ends]
        self.env["pan.loan.repay"].create(
            {"loan_id": loan.id, "date": "2026-12-20", "interest": 10}
        ).action_repay()
        self.assertEqual([self.balance(self.long, day) for day in ends], before)
        self.assertAlmostEqual(self.balance(self.long, "2026-12-20"), 60000, 2)
        paid = sum(p + i for _d, p, i in self.read(loan))
        self.assertAlmostEqual(self.balance(self.short, "2026-12-20"), -paid, 2)
        self.assertNotEqual(rows, self.read(loan))

    def test_missing_entry(self):
        loan = self.loan(confirm=True)
        self.assertFalse(loan.has_missing_entries)
        waiting = loan.line_ids[-1].move_id
        waiting.unlink()
        self.assertTrue(loan.has_missing_entries)
        with freeze_time("2027-03-01"):
            loan.action_make_missing()
            self.assertFalse(loan.has_missing_entries)
            self.assertEqual(loan.state, "closed")
        self.check(self.read(loan), date(2025, 1, 15))
        loan.line_ids[5].move_id.button_draft()
        self.assertTrue(loan.has_missing_entries)
        loan.action_make_missing()
        self.check(self.read(loan), date(2025, 1, 15))

    def test_only_what_changed_is_made_again(self):
        loan = self.loan(12000, "2026-12-01", True, method="linear", count=60)
        moves = {line.date: line.move_id for line in loan.line_ids}
        loan.line_ids[20].interest += 1
        changed = [
            line.date for line in loan.line_ids if line.move_id != moves[line.date]
        ]
        self.assertEqual(changed, [loan.line_ids[20].date])
        self.check(self.read(loan), date(2026, 12, 1))

    def test_uninstall_takes_the_waiting_entries(self):
        loan = self.loan(12000, "2026-06-01", True, count=12)
        posted = loan.move_ids.filtered(lambda move: move.state == "posted")
        uninstall_hook(self.env)
        self.assertEqual(loan.move_ids, posted)

    def test_compute_again_keeps_the_terms(self):
        """Opened again, the form says what the schedule was made with"""
        loan = self.loan(6000, "2026-12-01", True, method="linear", interest_rate=5.5)
        before = self.read(loan)
        action = self.env["pan.loan.compute"].with_context(default_loan_id=loan.id)
        with Form(action) as form:
            self.assertEqual(
                (form.method, form.interest_rate, form.months, form.count),
                ("linear", 5.5, "1", 24),
            )
        form.record.action_compute()
        self.assertEqual(self.read(loan), before)
        # A schedule that was typed has no rate: not filled in is not zero
        loan.interest_rate = 0
        with self.assertRaisesRegex(UserError, "has interest"):
            self.compute(loan, interest_rate=0)

    def test_cancelled_entries_are_not_counted(self):
        self.company.restrictive_audit_trail = True
        loan = self.loan(12000, "2026-06-01", True, count=12)
        count = loan.move_count
        loan.action_draft()
        self.assertEqual(loan.move_count, 0)
        loan.action_confirm()
        self.assertEqual(loan.move_count, count)
        action = loan.action_view_moves()
        self.assertEqual(self.env["account.move"].search_count(action["domain"]), count)

    def long_on(self, *days):
        return [self.balance(self.long, day) for day in days]

    def test_old_entry_made_again_after_a_change(self):
        """36 payments of 1000 from February, and today it becomes 5 for the rest: the
        months before keep what they said, also when an old entry is made again"""
        loan = self.loan(36000, "2026-01-15", True, count=36, interest_rate=0)
        days = ("2026-01-15", "2026-06-30", "2026-09-30", "2026-11-30")
        before = self.long_on(*days)
        self.assertEqual(before, [12000, 17000, 20000, 22000])
        self.compute(loan, count=5, interest_rate=0)
        self.assertEqual(self.long_on(*days, "2026-12-20"), [*before, 36000])

        def counts(day):
            return loan.move_ids.filtered(
                lambda move: (
                    str(move.date) == day
                    and move.state == "posted"
                    and not move._pan_is_reversed()
                )
            )

        for day in ("2026-03-15", "2026-01-15"):
            for undo in ("draft", "delete", "reverse"):
                entry = counts(day)
                if undo == "reverse":
                    entry._reverse_moves([{"date": day}], cancel=True)
                else:
                    entry.button_draft()
                if undo == "delete":
                    entry.with_context(force_delete=True).unlink()
                self.env.invalidate_all()
                self.assertTrue(loan.has_missing_entries)
                loan.action_make_missing()
                self.assertFalse(loan.has_missing_entries)
                self.assertEqual(len(counts(day)), 1)
                self.assertEqual(self.long_on(*days, "2026-12-20"), [*before, 36000])

    def test_not_back_to_draft_after_the_lock(self):
        """The interest of last year would leave the books, and never come back"""
        loan = self.loan(confirm=True)
        rows = self.read(loan)
        self.company.fiscalyear_lock_date = "2025-12-31"
        with self.assertRaisesRegex(UserError, "locked period"):
            loan.action_draft()
        self.check(rows, date(2025, 1, 15))
        loan.action_cancel()
        with self.assertRaisesRegex(UserError, "locked period"):
            loan.action_draft()

    def test_not_back_to_draft_when_matched(self):
        loan = self.loan(12000, "2026-01-15", True, count=12)
        item = loan.line_ids[0].payment_item_id
        bank = self.env["account.move"].create(
            {
                "date": item.date,
                "line_ids": [
                    Command.create(
                        {"account_id": self.short.id, "balance": -item.balance}
                    ),
                    Command.create(
                        {"account_id": self.interest.id, "balance": item.balance}
                    ),
                ],
            }
        )
        bank.action_post()
        (bank.line_ids[0] + item).reconcile()
        with self.assertRaisesRegex(UserError, "Unreconcile"):
            loan.action_draft()
        item.remove_move_reconcile()
        loan.action_draft()
        self.assertEqual(loan.state, "draft")

    def test_reversal_that_is_reversed(self):
        loan = self.loan(confirm=True)
        line = loan.line_ids[7]
        back = line.move_id._reverse_moves([{"date": line.date}], cancel=True)
        self.assertTrue(loan.has_missing_entries)
        back._reverse_moves([{"date": line.date}], cancel=True)
        self.env.invalidate_all()
        self.assertTrue(line.is_booked)
        self.assertFalse(loan.has_missing_entries)
        loan.action_make_missing()
        self.check(self.read(loan), date(2025, 1, 15))
        loan.action_draft()
        for account in (self.long, self.short, self.interest):
            self.assertEqual(self.balance(account, "2040-01-01"), 0)

    def test_reversed_with_the_button(self):
        """It proposes today; the payment was of a year that is over"""
        loan = self.loan(12000, "2026-01-15", True, method="linear")
        rows = self.read(loan)
        for day in ("2026-12-20", "2027-01-20"):
            with freeze_time(day):
                loan.line_ids[9].move_id._reverse_moves([{"date": day}], cancel=True)
                self.assertTrue(loan.has_missing_entries)
                loan.action_make_missing()
                self.assertFalse(loan.has_missing_entries)
                self.check(rows, date(2026, 1, 15))

    def test_lender_changes(self):
        loan = self.loan(confirm=True, day="2026-07-15")
        loan.partner_id = self.partner_a
        waiting = loan.move_ids.filtered(lambda move: move.state == "draft")
        self.assertEqual(waiting.line_ids.partner_id, self.partner_a)
        self.assertTrue(all(i.partner_id for i in waiting.line_ids))

    def test_end_of_month_is_remembered(self):
        loan = self.loan(
            600, "2026-04-01", count=6, first_date="2026-04-30", end_of_month=True
        )
        days = loan.line_ids.mapped("date")
        self.compute(loan, count=6, interest_rate=3)
        self.assertEqual(loan.line_ids.mapped("date"), days)

    def test_terms_of_another_company(self):
        other = self.setup_other_company()["company"]
        user = new_test_user(
            self.env,
            "loan_other",
            "account.group_account_user",
            company_id=other.id,
            company_ids=[Command.set(other.ids)],
        )
        loan = self.loan()
        with self.assertRaises(AccessError):
            self.env["pan.loan.compute"].with_user(user).create({"loan_id": loan.id})

    def test_state_not_by_hand(self):
        """Draft by a call from outside: it could be deleted, and the entries would stay"""
        loan = self.loan(confirm=True)
        user = new_test_user(self.env, "loan_hand", "account.group_account_user")
        own = loan.with_user(user)
        for vals in ({"state": "draft"}, {"move_ids": [Command.clear()]}):
            with self.assertRaisesRegex(UserError, "with the buttons only"):
                own.write(vals)
        with self.assertRaisesRegex(UserError, "with the buttons only"):
            own.move_ids[0].pan_loan_id = False
        with self.assertRaisesRegex(UserError, "with the buttons only"):
            own.copy({"state": "running"})
        with self.assertRaises(UserError):
            own.unlink()
        self.assertTrue(loan.move_ids)
        own.action_draft()
        self.assertEqual(loan.state, "draft")
        own.action_confirm()
        self.assertTrue(loan.move_ids)

    def test_invoice_with_a_link_stays(self):
        invoice = self.init_invoice("out_invoice", amounts=[100], post=True)
        loan = self.loan(confirm=True)
        invoice.sudo().pan_loan_id = loan
        loan.action_cancel()
        self.assertEqual(invoice.state, "posted")
        self.assertFalse(invoice.reversal_move_ids)
        self.assertEqual(self.balance(self.long, "2099-12-31"), 0)
