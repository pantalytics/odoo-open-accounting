# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""The short-term cash forecast: against the story of each test, and in random books
against Python that goes through the invoices and payments one by one."""

import importlib.util
from datetime import date, timedelta
from decimal import Decimal
from random import Random

from freezegun import freeze_time

from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tools.misc import file_path

from odoo.addons.pan_accounting_statements import hooks

from .common import DAY, StatementsCommon

# the ends of the four columns on 10 May 2026, with a fiscal year that ends in June
ENDS = [date(2026, 5, 31), date(2026, 4, 30), date(2026, 6, 30), date(2025, 6, 30)]


@tagged("post_install", "-at_install")
@freeze_time(DAY)
class TestCashForecast(StatementsCommon):
    def bill(self, day, due, amount, kind="out_invoice", currency=None, company=None):
        company = company or self.company
        move = (
            self.env["account.move"]
            .with_company(company)
            .create(
                {
                    "move_type": kind,
                    "partner_id": self.partner_a.id,
                    "invoice_date": day,
                    "date": day,
                    "invoice_payment_term_id": False,
                    "invoice_date_due": due,
                    "currency_id": (currency or company.currency_id).id,
                    "invoice_line_ids": [
                        Command.create(
                            {"name": "x", "price_unit": amount, "tax_ids": False}
                        )
                    ],
                }
            )
        )
        move.action_post()
        return move

    def pay(self, move, day, amount):
        self.env["account.payment.register"].with_context(
            active_model="account.move", active_ids=move.ids
        ).create({"payment_date": day, "amount": amount})._create_payments()

    def forecast(self, number=0, companies=None):
        return self.column("summary", number, companies)["cash_forecast"]

    def test_by_hand(self):
        """The column of May ends on the 31st, so due up to 30 June counts"""
        self.bill("2026-01-10", "2026-02-10", 1000)  # overdue
        self.bill("2026-05-02", "2026-06-30", 200)  # the last day
        self.bill("2026-05-02", "2026-07-01", 5000)  # a day too late
        self.bill("2026-05-03", "2026-06-15", 300, "in_invoice")
        self.bill("2026-05-03", "2026-05-20", 40, "out_refund")
        self.assertEqual(self.forecast(), 1000 + 200 - 300 - 40)
        # April ends on the 30th: only the overdue one was there
        self.assertEqual(self.forecast(1), 1000)
        self.assertEqual(self.forecast(3), 0)

    def test_payments(self):
        """A payment counts from its own day: a part of it, and one that came first"""
        move = self.bill("2026-04-05", "2026-04-20", 1000)
        self.pay(move, "2026-04-25", 250)
        self.pay(move, "2026-05-08", 350)
        self.assertEqual((self.forecast(1), self.forecast()), (750, 400))
        # money without an invoice is less to expect
        self.entry(
            "2026-05-09",
            (self.accounts["asset_cash"], 90),
            (self.accounts["asset_receivable"], -90),
        )
        self.assertEqual(self.forecast(), 310)

    def test_a_draft_does_not_count(self):
        self.bill("2026-05-02", "2026-05-20", 100).button_draft()
        self.assertEqual(self.forecast(), 0)

    def test_a_payment_in_draft(self):
        """It is not in the books, so the invoice is still open, as Receivable says"""
        move = self.bill("2026-05-02", "2026-05-20", 100)
        self.pay(move, "2026-05-05", 100)
        self.assertEqual(self.forecast(), 0)
        items = move.line_ids.filtered(lambda ln: ln.account_id.reconcile)
        items.matched_credit_ids.credit_move_id.move_id.button_draft()
        found = self.column("summary")
        self.assertEqual((found["receivable"], found["cash_forecast"]), (100, 100))

    def test_other_currency(self):
        """At the rate of the invoice, as Receivable; a payment at another rate settles it"""
        currency = self.setup_other_currency(
            "EUR", rates=[("2026-01-01", 2.0), ("2026-05-05", 4.0)]
        )
        move = self.bill("2026-04-02", "2026-05-01", 1000, currency=currency)
        self.bill("2026-05-06", "2026-06-01", 100, "in_invoice", currency=currency)
        self.assertEqual(self.forecast(1), 500)
        self.assertEqual(self.forecast(), 500 - 25)
        self.pay(move, "2026-05-07", 400)
        self.assertAlmostEqual(self.forecast(), 300 - 25, 2)
        self.pay(move, "2026-05-08", 600)
        self.assertAlmostEqual(self.forecast(), -25, 2)

    def test_several_companies(self):
        """A branch and a second company add up, each its own; two currencies are refused"""
        other = self.setup_other_company(name="Second")["company"]
        branch = self.env["res.company"].create(
            {"name": "Branch", "parent_id": self.company.id}
        )
        self.cr.precommit.run()
        self.env.user.company_ids += other + branch
        everything = self.company + other + branch
        self.env = self.env(
            context={**self.env.context, "allowed_company_ids": everything.ids}
        )
        if other.currency_id != self.company.currency_id:
            with self.assertRaisesRegex(UserError, "different currencies"):
                self.forecast(companies=everything)
            other.currency_id = self.company.currency_id
        self.bill("2026-05-02", "2026-05-20", 100)
        self.bill("2026-05-02", "2026-05-20", 7, company=branch)
        self.bill("2026-05-02", "2026-05-20", 30, "in_invoice", company=other)
        self.assertEqual(self.forecast(companies=everything), 77)
        self.assertEqual(self.forecast(companies=self.company), 100)
        self.assertEqual(self.forecast(companies=branch), 7)
        self.assertEqual(self.forecast(companies=other), -30)

    def test_random_books(self):
        random, story = Random(7), []
        for _number in range(40):
            day = DAY - timedelta(days=random.randint(0, 420))
            due = day + timedelta(days=random.randint(0, 90))
            kind = random.choice(
                ("out_invoice", "in_invoice", "out_refund", "in_refund")
            )
            sign = 1 if kind in ("out_invoice", "in_refund") else -1
            amount = Decimal(random.randint(1000, 10**6)) / 100
            move, left, paid = self.bill(day, due, float(amount), kind), amount, []
            for _part in range(random.randint(0, 3)):
                part = Decimal(random.randint(1, int(left * 100))) / 100
                when = min(day + timedelta(days=random.randint(0, 200)), DAY)
                if part < left:
                    self.pay(move, when, float(part))
                    paid.append((when, part))
                    left -= part
            story.append((day, due, sign, amount, paid))
        for number, end in enumerate(ENDS):
            expected = sum(
                sign * (amount - sum(part for when, part in paid if when <= end))
                for day, due, sign, amount, paid in story
                if day <= end and due <= end + timedelta(days=30)
            )
            self.assertAlmostEqual(self.forecast(number), float(expected), 2)

    # An update --------------------------------------------------------------------

    def update(self):
        path = file_path(
            "pan_accounting_statements/migrations/19.0.1.1.0/post-cash_forecast.py"
        )
        spec = importlib.util.spec_from_file_location("post_migrate", path)
        script = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(script)
        script.migrate(self.env.cr, "19.0.1.0.0")
        self.env.invalidate_all()

    def test_update(self):
        """It brings the line once, and leaves what the user made of the report"""
        report = self.env.ref("pan_accounting_statements.mis_report_summary")
        line = report.kpi_ids.filtered(lambda k: k.name == "cash_forecast")
        self.assertEqual(len(line), 1)
        line.unlink()
        changed = report.kpi_ids.filtered(lambda k: k.name == "income")
        changed.write({"description": "Turnover", "expression": "12"})
        self.env.ref(
            "pan_accounting_statements.mis_report_summary_current_ratio"
        ).unlink()
        names = set(report.kpi_ids.mapped("name"))
        self.update()
        self.assertEqual(set(report.kpi_ids.mapped("name")), names | {"cash_forecast"})
        self.assertEqual((changed.description, changed.expression), ("Turnover", "12"))
        self.bill("2026-05-02", "2026-05-20", 100)
        self.assertEqual(self.forecast(), 100)
        self.update()
        self.assertEqual(len(report.kpi_ids), len(names) + 1)

    def test_update_without_the_report(self):
        report = self.env.ref("pan_accounting_statements.mis_report_summary")
        self.env.ref("pan_accounting_statements.mis_instance_summary").unlink()
        report.unlink()
        self.update()
        self.assertFalse(
            self.env.ref(
                "pan_accounting_statements.mis_report_summary_cash_forecast", False
            )
        )

    def test_uninstall(self):
        """A copy of the user stays, without the line that only our code can count"""
        report = self.env.ref("pan_accounting_statements.mis_report_summary")
        copy = report.copy()
        hooks.uninstall_hook(self.env)
        names = copy.kpi_ids.mapped("name")
        self.assertIn("receivable", names)
        self.assertNotIn("cash_forecast", names)
