# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from datetime import date

from lxml import etree

from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import Form, new_test_user, tagged
from odoo.tools import mute_logger

from ..models.res_company import intrastat_due
from .common import YearEndCommon


@tagged("post_install", "-at_install")
class TestClosing(YearEndCommon):
    def found(self, closing, code):
        check = self.check(closing, code)
        return check.status, check.item_count, round(check.amount, 2)

    def test_a_new_checklist_shows_its_checks(self):
        """One button on what is not saved yet, and who closes it after the review"""
        form = Form(self.env["pan.closing"])
        form.day = "2025-12-31"
        closing = form.save()
        closing.action_refresh()
        self.assertTrue(closing.check_ids)
        arch = etree.fromstring(closing.get_view(view_type="form")["arch"])
        [button] = arch.xpath(
            "//header/button[@name='action_refresh'][@invisible='id']"
        )
        self.assertEqual(button.get("string"), "Show Checks")
        self.assertFalse(arch.xpath("//field[@name='waits_for']"))
        keeper = new_test_user(
            self.env,
            "closing_keeper",
            "base.group_user,account.group_account_user",
            company_id=self.company.id,
            company_ids=[Command.set(self.company.ids)],
        )
        closing = closing.with_user(keeper)
        closing.action_review()
        arch = etree.fromstring(closing.get_view(view_type="form")["arch"])
        self.assertFalse(arch.xpath("//header/button[@name='action_close']"))
        self.assertTrue(arch.xpath("//field[@name='waits_for']"))
        self.assertEqual(closing.waits_for, "Administrator")

    def test_intrastat_due(self):
        # Counted on a calendar: February 2027 starts on a Monday, May 2027 on a Saturday
        self.assertEqual(intrastat_due("NL", date(2027, 1, 31)), date(2027, 2, 12))
        self.assertEqual(intrastat_due("NL", date(2027, 4, 30)), date(2027, 5, 14))
        self.assertEqual(intrastat_due("NL", date(2026, 12, 31)), date(2027, 1, 14))
        self.assertEqual(intrastat_due("BE", date(2027, 1, 31)), date(2027, 2, 20))

    # --- Periods ------------------------------------------------------------------------

    def test_periods(self):
        cases = (
            ("month", "2025-02-10", "2025-02-01", "2025-02-28", "February 2025"),
            ("quarter", "2025-05-10", "2025-04-01", "2025-06-30", None),
            ("year", "2025-05-10", "2025-01-01", "2025-12-31", "2025"),
        )
        for kind, day, start, end, name in cases:
            closing = self.closing(day, kind)
            self.assertEqual(
                (closing.date_from, closing.date_to), (self.day(start), self.day(end))
            )
            if name:
                self.assertEqual(closing.display_name, name)
        with mute_logger("odoo.sql_db"), self.assertRaises(Exception):
            with self.env.cr.savepoint():
                self.closing("2025-12-01", "year")

    def test_year_from_july(self):
        self.company.write({"fiscalyear_last_month": "6", "fiscalyear_last_day": 30})
        year = self.closing("2025-05-10")
        self.assertEqual(
            (year.date_from, year.date_to),
            (self.day("2024-07-01"), self.day("2025-06-30")),
        )
        quarter = self.closing("2025-05-10", "quarter")
        self.assertEqual(
            (quarter.date_from, quarter.date_to),
            (self.day("2025-04-01"), self.day("2025-06-30")),
        )

    def test_long_first_year(self):
        self.env["account.fiscal.year"].create(
            {
                "name": "Start",
                "date_from": "2024-09-01",
                "date_to": "2025-12-31",
                "company_id": self.company.id,
            }
        )
        year = self.closing()
        self.assertEqual(year.date_from, self.day("2024-09-01"))
        quarter = self.closing("2025-12-31", "quarter")
        self.assertEqual(quarter.date_from, self.day("2025-12-01"))

    # --- Checks ---------------------------------------------------------------------------

    def test_draft_and_missing_number(self):
        closing = self.closing()
        self.assertEqual(self.found(closing, "draft"), ("passed", 0, 0))
        self.assertEqual(self.found(closing, "sequence"), ("passed", 0, 0))
        journal = self.company_data["default_journal_misc"]
        moves = self.env["account.move"]
        for _index in range(4):
            moves += self.entry(
                "2025-05-01", (self.bank, 5), (self.equity, -5), journal=journal
            )
        self.assertEqual(self.found(closing, "sequence")[0], "passed")
        self.sql(
            "UPDATE account_move SET sequence_number = 9, name = 'X9' WHERE id = %s"
            % moves[3].id
            + " RETURNING id"
        )
        self.env.invalidate_all()
        check = self.check(closing, "sequence")
        self.assertEqual((check.status, check.item_count), ("todo", 1))
        self.assertIn("Missing numbers: 5", check.result)
        self.assertEqual(
            check.action_open_items()["domain"], [("id", "in", moves[3].ids)]
        )
        draft = self.entry("2025-06-01", (self.bank, 5), (self.equity, -5), post=False)
        self.entry("2026-01-01", (self.bank, 5), (self.equity, -5), post=False)
        self.assertEqual(self.found(closing, "draft"), ("todo", 1, 0))
        action = self.check(closing, "draft").action_open_items()
        self.assertEqual(self.env[action["res_model"]].search(action["domain"]), draft)

    def test_bank(self):
        journal = self.company_data["default_journal_bank"]
        Line = self.env["account.bank.statement.line"]
        lines = Line.create(
            [
                {"journal_id": journal.id, "date": day, "payment_ref": day, "amount": x}
                for day, x in (("2025-11-01", 100), ("2025-12-30", -30))
            ]
        )
        closing = self.closing()
        self.assertEqual(self.found(closing, "bank_unmatched"), ("todo", 2, 0))
        self.assertIn("no statement", self.check(closing, "bank_balance").result)
        self.env["account.bank.statement"].create(
            {
                "balance_start": 0,
                "balance_end_real": 100,
                "line_ids": [Command.set(lines[0].ids)],
            }
        )
        # The statement of November and what came after it
        self.assertEqual(self.found(closing, "bank_balance")[0], "passed")
        # A later day does not count
        Line.create(
            {
                "journal_id": journal.id,
                "date": "2026-01-02",
                "payment_ref": "later",
                "amount": 7,
            }
        )
        self.assertEqual(self.found(closing, "bank_balance")[0], "passed")
        self.entry("2025-12-31", (self.bank, 12.34), (self.expense, -12.34))
        check = self.check(closing, "bank_balance")
        self.assertEqual(check.status, "todo")
        books = self.sql(
            "SELECT SUM(balance) FROM account_move_line WHERE account_id = %s "
            "AND date <= '2025-12-31' AND parent_state = 'posted'",
            self.bank.id,
        )[0][0]
        self.assertAlmostEqual(float(books), 82.34)
        self.assertIn("82.34", check.result)
        self.assertIn("70.00", check.result)
        # The two transactions are on the suspense account
        self.assertEqual(self.found(closing, "suspense")[2], -70)

    def test_receivables(self):
        def open_(partner, amount, day="2025-12-01", due="2025-12-31"):
            more = {"partner_id": partner.id, "date_maturity": due}
            return self.entry(
                day, (self.receivable, amount, more), (self.revenue, -amount)
            ).line_ids[0]

        closing = self.closing()
        old = open_(self.customer, 100, "2025-09-01", "2025-09-30")
        codes = ("receivable_ledger", "negative_receivable", "overdue_receivable")
        self.assertEqual(
            [self.found(closing, code)[0] for code in codes],
            ["passed", "passed", "todo"],
        )
        self.assertEqual(self.found(closing, "overdue_receivable"), ("todo", 1, 100))
        # Paid in January: open at the end of the year all the same
        paid = open_(self.customer, -40, "2026-01-10")
        (old + paid).reconcile()
        self.assertEqual(self.found(closing, "overdue_receivable"), ("todo", 1, 100))
        # Paid in December: only the rest
        partly = open_(self.customer, -25, "2025-12-10")
        (old + partly).reconcile()
        self.assertEqual(self.found(closing, "overdue_receivable"), ("todo", 1, 75))
        open_(self.other, -60)
        self.assertEqual(self.found(closing, "negative_receivable"), ("todo", 1, -60))
        nobody = self.entry("2025-12-05", (self.receivable, 8), (self.revenue, -8))
        self.assertEqual(self.found(closing, "no_partner"), ("todo", 1, 8))
        action = self.check(closing, "no_partner").action_open_items()
        self.assertEqual(action["domain"], [("id", "in", nobody.line_ids[0].ids)])
        # A payment of one contact on the invoice of another
        invoice, cross = open_(self.customer, 50), open_(self.other, -50)
        (invoice + cross).reconcile()
        check = self.check(closing, "receivable_ledger")
        self.assertEqual((check.status, check.item_count), ("todo", 2))
        total = self.sql(
            "SELECT SUM(balance) FROM account_move_line WHERE account_id = %s "
            "AND parent_state = 'posted' AND date <= '2025-12-31'",
            self.receivable.id,
        )[0][0]
        items = self.env["account.move.line"]._pan_open_items(
            self.company, closing.date_to
        )
        listed = sum(i["open"] for i in items if i["account_id"] == self.receivable.id)
        self.assertAlmostEqual(listed, float(total))

    def test_the_tax_office_needs_no_contact(self):
        account = self.payable.copy()
        self.env["account.tax.group"].create(
            {
                "name": "Taxes",
                "company_id": self.company.id,
                "tax_payable_account_id": account.id,
            }
        )
        self.entry("2025-06-01", (self.bank, 5), (account, -5))
        closing = self.closing()
        self.assertEqual(self.found(closing, "no_partner")[:2], ("passed", 0))
        self.entry("2025-06-01", (self.bank, 5), (self.payable, -5))
        self.assertEqual(self.found(closing, "no_partner"), ("todo", 1, -5))

    def test_allocation(self):
        self.entry("2024-05-01", (self.bank, 300), (self.revenue, -300))
        self.entry("2025-05-01", (self.bank, 50), (self.revenue, -50))
        closing = self.closing()
        self.assertEqual(self.found(closing, "allocation"), ("todo", 1, 300))
        self.assertFalse(self.check(self.closing(kind="month"), "allocation"))
        unaffected = self.company.get_unaffected_earnings_account()
        self.entry("2025-06-01", (unaffected, 300), (self.equity, -300))
        self.assertEqual(self.found(closing, "allocation"), ("passed", 0, 0))

    def test_assets(self):
        journal = self.company_data["default_journal_misc"]
        profile = self.env["account.asset.profile"].create(
            {
                "name": "Machines",
                "account_asset_id": self.company_data["default_account_assets"].id,
                "account_depreciation_id": self.company_data["default_account_assets"]
                .copy()
                .id,
                "account_expense_depreciation_id": self.expense.id,
                "journal_id": journal.id,
                "method_time": "year",
                "method_number": 4,
                "method_period": "year",
            }
        )
        asset = self.env["account.asset"].create(
            {
                "name": "Press",
                "profile_id": profile.id,
                "purchase_value": 1000,
                "date_start": "2025-01-01",
            }
        )
        closing = self.closing()
        self.assertEqual(self.found(closing, "asset_draft"), ("todo", 1, 1000))
        self.assertEqual(self.found(closing, "depreciation")[0], "passed")
        asset.validate()
        asset.compute_depreciation_board()
        self.assertEqual(self.found(closing, "asset_draft")[0], "passed")
        self.assertEqual(self.found(closing, "depreciation"), ("todo", 1, 250))
        asset._compute_entries(closing.date_to)
        self.assertEqual(self.found(closing, "depreciation")[0], "passed")
        # Taken back on the asset, it is a line to post again
        line = asset.depreciation_line_ids.filtered(
            lambda line: line.type == "depreciate" and line.move_id
        )
        self.env["wiz.asset.move.reverse"].create(
            {"line_id": line.id, "date_reversal": "2025-12-31"}
        ).reverse_move()
        self.assertEqual(self.found(closing, "depreciation"), ("todo", 1, 250))
        self.assertNotIn("by hand", self.check(closing, "depreciation").result)
        asset._compute_entries(closing.date_to)
        self.assertEqual(self.found(closing, "depreciation")[0], "passed")
        # Reversed by hand, the asset still has it as posted. In January: this year does
        # not lose it, and January says so.
        january = self.closing("2026-01-31", "month")
        self.assertEqual(self.found(january, "depreciation")[0], "passed")
        back = line.move_id._reverse_moves([{"date": "2026-01-10"}], cancel=True)
        self.assertEqual(self.found(closing, "depreciation")[0], "passed")
        self.assertEqual(self.found(january, "depreciation"), ("todo", 1, 250))
        back._reverse_moves([{"date": "2026-01-10"}], cancel=True)
        self.assertEqual(self.found(january, "depreciation")[0], "passed")
        line.move_id._reverse_moves([{"date": "2025-12-31"}], cancel=True)
        self.assertEqual(self.found(closing, "depreciation"), ("todo", 1, 250))
        self.assertEqual(
            self.check(closing, "depreciation").result, "Entries reversed by hand: 1"
        )

    # --- Decisions ------------------------------------------------------------------------

    def test_decide(self):
        self.env["pan.closing.template"].create({"name": "Inventory counted"})
        closing = self.closing()
        hand = closing.check_ids.filtered(lambda check: not check.code)
        self.assertEqual((hand.name, hand.status), ("Inventory counted", "todo"))
        hand.action_reviewed()
        self.assertEqual(hand.status, "reviewed")
        self.assertEqual(hand.decided_by_id, self.env.user)
        self.assertTrue(hand.decided_on)
        with self.assertRaises(UserError):
            hand.action_anomaly()
        hand.note = "Counted twice"
        hand.action_anomaly()
        self.assertEqual((hand.status, closing.anomaly_count), ("anomaly", 1))
        hand.action_reset()
        self.assertEqual((hand.status, hand.decided_by_id.id), ("todo", False))

    def test_new_finding_opens_again(self):
        self.entry("2025-06-01", (self.bank, 5), (self.equity, -5), post=False)
        closing = self.closing()
        check = self.check(closing, "draft")
        check.action_reviewed()
        self.assertEqual(self.found(closing, "draft")[0], "reviewed")
        self.entry("2025-07-01", (self.bank, 5), (self.equity, -5), post=False)
        self.assertEqual(self.found(closing, "draft")[0], "todo")

    def test_no_shortcuts(self):
        closing = self.closing()
        user = self.env["res.users"].create(
            {
                "name": "Bookkeeper",
                "login": "pan_book",
                "group_ids": [
                    Command.set(self.env.ref("account.group_account_user").ids)
                ],
                "company_id": self.company.id,
                "company_ids": [Command.set(self.company.ids)],
            }
        )
        mine = closing.with_user(user)
        with self.assertRaises(UserError):
            mine.write({"state": "closed"})
        with self.assertRaises(UserError):
            mine.check_ids[0].write({"decision": "reviewed"})
        with self.assertRaises(UserError):
            mine.check_ids[0].unlink()
        with self.assertRaises(UserError):
            mine.create({"kind": "month", "day": "2025-01-01", "state": "closed"})
        mine.write(
            {"check_ids": [Command.create({"name": "Ask the client about the car"})]}
        )
        own = mine.check_ids.filtered(lambda check: not check.template_id)
        self.assertEqual(own.status, "todo")
        mine.check_ids[0].note = "Looked at it"
        own.action_delete()
        self.assertFalse(own.exists())
        # A trash button on every line, and all but one of them refuse
        arch = etree.fromstring(mine.get_view(view_type="form")["arch"])
        checks = arch.find(".//field[@name='check_ids']/list")
        self.assertEqual(checks.get("delete"), "0")
        button = checks.find("button[@name='action_delete']")
        self.assertIn("template_id", button.get("invisible"))

    # --- Closing --------------------------------------------------------------------------

    def close(self, closing, **vals):
        action = closing.action_close()
        dialog = (
            self.env[action["res_model"]].with_context(**action["context"]).create(vals)
        )
        dialog.action_close()
        return dialog

    def test_close_and_reopen(self):
        self.company.fiscalyear_lock_date = "2024-12-31"
        self.entry("2025-06-01", (self.accrual, -5), (self.expense, 5))
        closing = self.closing()
        closing.action_review()
        dialog = self.env["pan.closing.close"].create({"closing_id": closing.id})
        self.assertTrue(dialog.lock and dialog.lock_tax)
        self.assertNotIn("lock", dialog.check_ids.mapped("code"))
        dialog.lock = dialog.lock_tax = False
        self.assertIn("lock", dialog.check_ids.mapped("code"))
        self.close(closing)
        self.assertEqual(closing.state, "closed")
        self.assertEqual(self.company.fiscalyear_lock_date, self.day("2025-12-31"))
        self.assertEqual(self.company.tax_lock_date, self.day("2025-12-31"))
        self.assertEqual(self.check(closing, "lock").status, "passed")
        # What it said stays, whatever happens later
        self.company.sudo().fiscalyear_lock_date = False
        self.assertEqual(self.check(closing, "lock").status, "passed")
        self.company.sudo().fiscalyear_lock_date = "2025-12-31"
        for change in (
            lambda: closing.write({"day": "2024-01-01"}),
            lambda: closing.check_ids[0].write({"note": "x"}),
            lambda: closing.check_ids[0].action_reviewed(),
            closing.unlink,
        ):
            with self.assertRaises(UserError):
                change()
        with self.assertRaises(UserError):
            closing._pan_close(True, True)
        self.env["pan.closing.reopen"].create(
            {"closing_id": closing.id, "reason": "A bill came late"}
        ).action_reopen()
        self.assertEqual(closing.state, "open")
        self.assertEqual(self.company.fiscalyear_lock_date, self.day("2024-12-31"))
        self.assertFalse(self.company.tax_lock_date)
        self.assertIn("A bill came late", closing.message_ids[0].body)

    def test_sale_and_purchase_locks_stay(self):
        self.company.sale_lock_date = "2025-06-30"
        self.company.purchase_lock_date = "2026-01-31"
        closing = self.closing()
        self.close(closing)
        closing._pan_reopen("test")
        self.assertEqual(self.company.sale_lock_date, self.day("2025-06-30"))
        self.assertEqual(self.company.purchase_lock_date, self.day("2026-01-31"))

    def test_reopen_leaves_a_later_lock(self):
        closing = self.closing()
        self.close(closing)
        self.company.tax_lock_date = "2026-01-31"
        closing._pan_reopen("test")
        self.assertEqual(self.company.tax_lock_date, self.day("2026-01-31"))
        self.assertFalse(self.company.fiscalyear_lock_date)

    def test_reopen_order(self):
        december, year = self.closing(kind="month"), self.closing()
        self.close(december)
        self.close(year)
        with self.assertRaises(UserError):
            december.action_reopen()
        year._pan_reopen("test")
        december._pan_reopen("test")
        self.assertFalse(self.company.fiscalyear_lock_date)

    def test_reopen_under_the_hard_lock(self):
        closing = self.closing()
        self.close(closing)
        self.company.hard_lock_date = "2025-12-31"
        with self.assertRaises(UserError):
            closing._pan_reopen("test")

    def test_running_period(self):
        closing = self.closing("2026-03-01", "month")
        with self.assertRaises(UserError):
            self.close(closing)

    def test_lock_date_never_goes_back(self):
        self.company.fiscalyear_lock_date = "2026-01-31"
        closing = self.closing()
        self.close(closing, lock=True, lock_tax=False)
        self.assertEqual(self.company.fiscalyear_lock_date, self.day("2026-01-31"))
        closing._pan_reopen("test")
        self.assertEqual(self.company.fiscalyear_lock_date, self.day("2026-01-31"))

    def test_open_bank_transaction_stops_the_lock(self):
        """Community's own rule for the lock date"""
        self.env["account.bank.statement.line"].create(
            {
                "journal_id": self.company_data["default_journal_bank"].id,
                "date": "2025-11-01",
                "payment_ref": "x",
                "amount": 10,
            }
        )
        closing = self.closing()
        with self.assertRaises(Exception) as caught, self.env.cr.savepoint():
            self.close(closing)
        self.assertEqual(type(caught.exception).__name__, "RedirectWarning")
        self.close(closing, lock=False, lock_tax=True)
        self.assertEqual(closing.state, "closed")

    def test_copy(self):
        closing = self.closing()
        self.close(closing)
        copy = closing.copy({"day": "2024-06-01"})
        self.assertEqual(copy.state, "open")
        self.assertFalse(copy.closed_by_id or copy.lock_set)
        self.assertTrue(copy.check_ids)

    def test_branch(self):
        branch = self.env["res.company"].create(
            {"name": "Branch", "parent_id": self.company.id}
        )
        self.env.user.company_ids += branch
        closing = self.closing()
        journal = self.env["account.journal"].create(
            {"name": "B", "code": "BRM", "type": "general", "company_id": branch.id}
        )
        self.entry(
            "2025-06-01",
            (self.bank, 5),
            (self.equity, -5),
            post=False,
            company=branch,
            journal=journal,
        )
        self.assertEqual(self.found(closing, "draft"), ("todo", 1, 0))
        # The list would be empty: the browser only shows the companies that are selected
        check = self.check(closing, "draft")
        with self.assertRaisesRegex(UserError, "Select Branch in the company menu"):
            check.with_context(allowed_company_ids=self.company.ids).action_open_items()
        both = (self.company | branch).ids
        action = check.with_context(allowed_company_ids=both).action_open_items()
        self.assertIn(branch.id, action["context"]["allowed_company_ids"])
        self.close(closing)
        of_branch = self.closing(company_id=branch.id)
        self.assertEqual(self.check(of_branch, "lock").status, "passed")

    def test_foreign_currency(self):
        if "pan.revaluation" not in self.env:
            self.skipTest("Without the revaluation there is nothing to compare")
        currency = self.setup_other_currency(
            "GBP", rates=[("2025-01-01", 2.0), ("2025-12-31", 4.0)]
        )
        more = {"partner_id": self.customer.id, "currency_id": currency.id}
        self.entry(
            "2025-06-01",
            (self.receivable, 100, {**more, "amount_currency": 200}),
            (self.revenue, -100),
        )
        closing = self.closing()
        # 200 at 2.0 was 100, at 4.0 it is 50
        self.assertEqual(self.found(closing, "currency"), ("todo", 1, -50))

    def test_deferral_reversed_by_hand(self):
        if "pan.deferral.line" not in self.env:
            self.skipTest("Without the app for deferrals")
        Account = self.env["account.account"]
        self.company.write(
            {
                "pan_deferral_method": "month",
                "pan_deferral_generate": "post",
                "pan_deferred_expense_account_id": Account.create(
                    {
                        "name": "Paid in advance",
                        "code": "199001",
                        "account_type": "asset_prepayments",
                    }
                ).id,
            }
        )

        def bill():
            move = self.env["account.move"].create(
                {
                    "move_type": "in_invoice",
                    "partner_id": self.customer.id,
                    "invoice_date": "2025-10-01",
                    "date": "2025-10-01",
                    "invoice_line_ids": [
                        Command.create(
                            {
                                "name": "A year",
                                "price_unit": 1200,
                                "start_date": "2025-10-01",
                                "end_date": "2026-09-30",
                                "tax_ids": [Command.clear()],
                            }
                        )
                    ],
                }
            )
            move.action_post()
            return move

        closing, move = self.closing(), bill()
        self.assertEqual(self.found(closing, "deferral")[0], "passed")
        entries = move.pan_deferral_entry_ids.sorted("date")
        november = entries.filtered(lambda m: m.date == self.day("2025-11-30"))
        back = november._reverse_moves([{"date": "2025-12-15"}], cancel=True)
        self.assertEqual(self.found(closing, "deferral"), ("todo", 1, 100))
        self.assertEqual(
            self.check(closing, "deferral").result, "Entries reversed by hand: 1"
        )
        back._reverse_moves([{"date": "2025-12-15"}], cancel=True)
        self.assertEqual(self.found(closing, "deferral")[0], "passed")
        # The one that took all of it out of the profit and loss
        entries[0]._reverse_moves([{"date": "2025-12-15"}], cancel=True)
        self.assertEqual(self.found(closing, "deferral"), ("todo", 12, 1200))
        # The bill itself taken back: nothing is left to defer
        move.button_draft()
        self.assertEqual(self.found(closing, "deferral")[0], "passed")

        # In one entry per month
        self.company.pan_deferral_generate = "manual"
        bill()
        self.assertEqual(self.found(closing, "deferral"), ("todo", 9, 900))
        self.env["pan.deferral.cutoff"].create({"date": "2025-12-31"}).generate()
        self.assertEqual(self.found(closing, "deferral")[0], "passed")
        cutoff = self.env["account.move"].search([("pan_deferral_cutoff", "=", True)])
        cutoff._reverse_moves([{"date": "2025-12-31"}], cancel=True)
        self.assertEqual(self.found(closing, "deferral"), ("todo", 9, 900))

    def test_loan_and_deferral(self):
        closing = self.closing()
        for code, model in (("loan", "pan.loan"), ("deferral", "pan.deferral.line")):
            check = self.check(closing, code)
            self.assertEqual(bool(check), model in self.env)
            if check:
                self.assertEqual(check.status, "passed")

    def test_intrastat(self):
        """A declaration that is not done is open; a correction takes the place of the one
        before it"""
        if "pan.intrastat.year" not in self.env:
            self.skipTest("Needs pan_accounting_intrastat")
        Declaration = self.env["intrastat.product.declaration"]
        self.company.country_id = self.env.ref("base.nl")

        def declare(month, flow="arrivals", **vals):
            return Declaration.create(
                {
                    "company_id": self.company.id,
                    "year": "2025",
                    "month": month,
                    "declaration_type": flow,
                    **vals,
                }
            )

        def due():
            rows = self.company._pan_returns(
                self.day("2025-01-01"), self.day("2025-12-31")
            )
            return [
                (row["name"], str(row["date_from"]), str(row["date_to"]), row["state"])
                for row in rows
                if row["name"].startswith("Intrastat")
            ]

        self.assertEqual(due(), [])
        february, dispatches = declare("02"), declare("02", "dispatches")
        declare("04", state="done")
        arrivals = ("Intrastat Arrivals", "2025-02-01", "2025-02-28")
        self.assertEqual(
            due(),
            [
                (*arrivals, "open"),
                ("Intrastat Dispatches", "2025-02-01", "2025-02-28", "open"),
                ("Intrastat Arrivals", "2025-04-01", "2025-04-30", "done"),
            ],
        )
        quarter = self.closing("2025-03-31", "quarter")
        self.assertEqual(self.found(quarter, "returns")[:2], ("todo", 2))
        # Confirmed is not done yet
        february.state = "confirmed"
        dispatches.state = "done"
        quarter.action_refresh()
        self.assertEqual(self.found(quarter, "returns")[:2], ("todo", 1))
        # Done, corrected, and the correction is done as well
        february.state = "done"
        quarter.action_refresh()
        self.assertEqual(self.found(quarter, "returns")[:2], ("passed", 0))
        correction = declare("02", revision=2)
        self.assertEqual(due()[0], (*arrivals, "open"))
        self.assertEqual(len(due()), 3)
        quarter.action_refresh()
        self.assertEqual(self.found(quarter, "returns")[:2], ("todo", 1))
        correction.state = "done"
        quarter.action_refresh()
        self.assertEqual(self.found(quarter, "returns")[:2], ("passed", 0))
