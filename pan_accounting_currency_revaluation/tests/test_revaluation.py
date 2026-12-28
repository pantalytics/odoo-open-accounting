# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""What is open on a day comes from the story of each test, in Decimal: rates as euros per
unit, amounts of invoices and payments. The books are read with SQL."""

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

CENT = Decimal("0.01")
# units per dollar, from that day on
RATES = {
    "EUR": {
        "2025-01-01": "0.80",
        "2025-06-01": "0.90",
        "2025-06-30": "0.95",
        "2025-07-15": "0.85",
        "2025-07-31": "0.88",
        "2025-08-20": "0.92",
        "2025-08-31": "1.00",
        "2025-09-10": "0.91",
    },
    "GBP": {"2025-01-01": "0.70", "2025-06-30": "0.75", "2025-07-31": "0.64"},
}


def rate(currency, day):
    return Decimal([r for d, r in sorted(RATES[currency].items()) if d <= str(day)][-1])


def value(amount, currency, day):
    amount = Decimal(str(amount)) / rate(currency, day)
    return amount.quantize(CENT, ROUND_HALF_UP)


@tagged("post_install", "-at_install")
@freeze_time("2025-12-15")
class TestRevaluation(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]  # keeps its books in dollars
        cls.company.write({"fiscalyear_last_month": "6", "fiscalyear_last_day": 30})
        cls.eur, cls.gbp = cls.env.ref("base.EUR"), cls.env.ref("base.GBP")
        (cls.eur + cls.gbp).active = True
        cls.env["res.currency.rate"].search([]).unlink()
        cls.env["res.currency.rate"].create(
            [
                {
                    "currency_id": cls.env.ref(f"base.{name}").id,
                    "name": day,
                    "rate": float(amount),
                    "company_id": cls.company.id,
                }
                for name, rates in RATES.items()
                for day, amount in rates.items()
            ]
        )
        cls.receivable = cls.company_data["default_account_receivable"]
        cls.payable = cls.company_data["default_account_payable"]
        cls.gain = cls.company.income_currency_exchange_account_id
        cls.loss = cls.company.expense_currency_exchange_account_id
        cls.bank = cls.env["account.journal"].create(
            {
                "name": "Euro bank",
                "type": "bank",
                "code": "EURB",
                "currency_id": cls.eur.id,
            }
        )

    def invoice(self, day, amount, currency=None, kind="out_invoice", company=None):
        move = (
            self.env["account.move"]
            .with_company(company or self.company)
            .create(
                {
                    "move_type": kind,
                    "partner_id": self.partner_a.id,
                    "invoice_date": day,
                    "date": day,
                    "currency_id": (currency or self.eur).id,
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

    def pay(self, invoice, day, amount, journal=None, currency=None):
        """A bank transaction, matched with the invoice"""
        sign = 1 if invoice.is_inbound() else -1
        journal = journal or self.bank
        vals = {
            "journal_id": journal.id,
            "date": day,
            "payment_ref": "paid",
            "amount": sign * amount,
        }
        line = self.env["account.bank.statement.line"].create(vals)
        _bank, suspense, _other = line._seek_for_lines()
        item = invoice.line_ids.filtered(
            lambda ln: ln.account_type in ("asset_receivable", "liability_payable")
        )
        suspense.account_id = item.account_id
        suspense.partner_id = item.partner_id
        (suspense + item).reconcile()
        return line

    def report(self, day, company=None, **rates):
        report = (
            self.env["pan.revaluation"]
            .with_company(company or self.company)
            .create({"date": day, "company_id": (company or self.company).id})
        )
        for line in report.rate_ids:
            if line.currency_id.name in rates:
                line.rate = rates[line.currency_id.name]
        return report

    def book(self, day, company=None, **rates):
        action = self.report(day, company, **rates).action_book()
        return self.env["account.move"].search(action["domain"], order="date")

    def balance(self, accounts, day, start="1900-01-01", company=None):
        self.env.flush_all()
        self.env.cr.execute(
            """SELECT COALESCE(SUM(balance), 0) FROM account_move_line
                WHERE account_id IN %s AND date BETWEEN %s AND %s AND company_id = %s
                  AND parent_state = 'posted'""",
            (accounts._ids, start, day, (company or self.company).id),
        )
        return Decimal(str(self.env.cr.fetchone()[0])).quantize(CENT)

    def result(self, day, start="1900-01-01", company=None):
        """Currency result up to a day: a gain is above 0"""
        return -self.balance(self.gain | self.loss, day, start, company)

    # ---------------------------------------------------------------------------------

    def test_months_partial_and_fiscal_year(self):
        """An invoice of June, paid for a part in July and for the rest in September. The
        year ends on 30 June."""
        invoice = self.invoice("2025-06-05", 1000)
        booked = value(1000, "EUR", "2025-06-05")
        self.assertEqual(self.balance(self.receivable, "2025-06-30"), booked)
        june = self.book("2025-06-30")
        self.assertEqual(june.mapped("date"), [date(2025, 6, 30), date(2025, 7, 1)])
        self.assertEqual(set(june.mapped("state")), {"posted"})
        self.assertEqual(
            self.balance(self.receivable, "2025-06-30"),
            value(1000, "EUR", "2025-06-30"),
        )
        last_year = value(1000, "EUR", "2025-06-30") - booked
        self.assertEqual(self.result("2025-06-30"), last_year)
        self.assertEqual(self.result("2025-07-01"), 0)

        self.pay(invoice, "2025-07-15", 400)
        first = value(400, "EUR", "2025-07-15")
        self.book("2025-07-31")
        self.assertEqual(
            self.balance(self.receivable, "2025-07-31"), value(600, "EUR", "2025-07-31")
        )
        # What was realized on 400, what is not yet on 600, and the 400 on the bank
        on_bank = value(400, "EUR", "2025-07-31") - first
        self.assertEqual(
            self.result("2025-07-31"),
            first + value(600, "EUR", "2025-07-31") - booked + on_bank,
        )
        self.book("2025-08-31")
        self.assertEqual(
            self.balance(self.receivable, "2025-08-31"), value(600, "EUR", "2025-08-31")
        )
        self.pay(invoice, "2025-09-10", 600)
        self.assertEqual(invoice.payment_state, "paid")
        realized = first + value(600, "EUR", "2025-09-10") - booked
        self.assertEqual(self.balance(self.receivable, "2025-12-31"), 0)
        self.assertEqual(self.result("2025-12-31"), realized)
        # Each fiscal year has its own part
        self.assertEqual(self.result("2025-12-31", "2025-07-01"), realized - last_year)
        # Now that it is paid, June is still what was open then
        row = self.report("2025-06-30").line_ids
        self.assertEqual(row.amount_currency, 1000)
        self.assertEqual(Decimal(str(row.difference)).quantize(CENT), last_year)
        # Nothing that was booked is left open on the account
        june.line_ids.invalidate_recordset()
        self.assertTrue(
            all(
                june.line_ids.filtered(
                    lambda i: i.account_id == self.receivable
                ).mapped("reconciled")
            )
        )

    def test_random_months(self):
        """Invoices, bills, credit notes, dollars and pounds, paid in parts by banks in
        euro and dollars, against a list kept here"""
        random, open_items, number = Random(7), [], 0
        dollars = self.company_data["default_journal_bank"]
        kinds = {
            "out_invoice": (1, self.receivable),
            "out_refund": (-1, self.receivable),
            "in_invoice": (-1, self.payable),
            "in_refund": (1, self.payable),
        }
        for month in (6, 7, 8):
            for _i in range(8):
                kind = random.choice(list(kinds))
                currency = random.choice([self.eur, self.eur, self.gbp])
                day = date(2025, month, random.randint(1, 14))
                amount = random.randint(1000, 90000) / 100
                move = self.invoice(day, amount, currency, kind)
                open_items.append([move, currency.name, Decimal(str(amount))])
            for item in random.sample(open_items, 7):
                move, name, left = item
                if not left:
                    continue
                number += 1
                day = date(2025, month, random.randint(15, 28))
                part = left if number % 2 else (left / 3).quantize(CENT)
                if name == "EUR":
                    self.pay(move, day, float(part))
                else:  # pounds: what arrives in dollars, settled in full
                    part = left
                    self.pay(move, day, float(value(left, name, day)), dollars)
                    if move.payment_state not in ("paid", "in_payment"):
                        part = left - Decimal(str(move.amount_residual)).quantize(CENT)
                item[2] = left - part
            end = {6: "2025-06-30", 7: "2025-07-31", 8: "2025-08-31"}[month]
            expected = {}
            for move, name, left in open_items:
                sign, account = kinds[move.move_type]
                key = account, name
                expected[key] = expected.get(key, 0) + sign * left
            report = self.report(end)
            found = {
                (line.account_id, line.currency_id.name): line
                for line in report.line_ids
                if line.account_id in self.receivable | self.payable
            }
            for key, amount in expected.items():
                if not amount:
                    self.assertFalse(found.get(key))
                    continue
                self.assertEqual(
                    Decimal(str(found[key].amount_currency)).quantize(CENT), amount
                )
                self.assertEqual(
                    Decimal(str(found[key].value)).quantize(CENT),
                    value(amount, key[1], end),
                )
            before = self.result(end)
            report.action_book()
            for account in self.receivable, self.payable:
                self.assertEqual(
                    self.balance(account, end),
                    sum(
                        value(a, k[1], end)
                        for k, a in expected.items()
                        if k[0] == account
                    ),
                )
            self.assertNotEqual(self.result(end), before)

    def test_bank_other_accounts_and_exclusion(self):
        Account = self.env["account.account"]
        loan, stock = Account.create(
            [
                {
                    "name": "Loan in euro",
                    "code": "245001",
                    "account_type": "liability_non_current",
                    "currency_id": self.eur.id,
                },
                # bought in euro, but it is worth what it cost
                {"name": "Stock", "code": "136001", "account_type": "asset_current"},
            ]
        )
        bank = self.bank.default_account_id
        rows = [(bank, 4500), (loan, -3600), (stock, -900)]
        self.env["account.move"].create(
            {
                "date": "2025-06-05",
                "line_ids": [
                    Command.create(
                        {
                            "account_id": account.id,
                            "currency_id": self.eur.id,
                            "amount_currency": amount,
                        }
                    )
                    for account, amount in rows
                ],
            }
        ).action_post()
        day, begin = "2025-06-30", "2025-06-05"
        report = self.report(day)
        self.assertEqual(report.line_ids.account_id, bank | loan)
        for line, amount in zip(
            report.line_ids.sorted("amount_currency"), (-3600, 4500), strict=True
        ):
            self.assertEqual(
                Decimal(str(line.difference)).quantize(CENT),
                value(amount, "EUR", day) - value(amount, "EUR", begin),
            )
        entry = self.book(day)[0]
        self.assertEqual(self.balance(bank, day), value(4500, "EUR", day))
        self.assertEqual(self.balance(loan, day), value(-3600, "EUR", day))
        # in euro nothing happened
        self.assertEqual(
            sum(
                entry.line_ids.filtered(lambda i: i.currency_id == self.eur).mapped(
                    "amount_currency"
                )
            ),
            0,
        )
        self.assertEqual(self.balance(bank, "2025-07-01"), value(4500, "EUR", begin))

        row = report.line_ids.filtered(lambda line: line.account_id == loan)
        row.action_exclude()
        row = report.line_ids.filtered(lambda line: line.account_id == loan)
        self.assertTrue(row.excluded)
        self.assertEqual(row.difference, 0)
        # Again for the same day: what was booked for the loan goes back
        again = self.book(day)[0]
        self.assertEqual(again.line_ids.account_id & (bank | loan), loan)
        self.assertEqual(self.balance(loan, day), value(-3600, "EUR", begin))
        report.invalidate_recordset()
        row.action_include()
        self.assertFalse(loan.pan_revaluation)
        stock.pan_revaluation = "yes"
        self.assertEqual(self.report(day).line_ids.account_id, bank | loan | stock)

    def test_again_only_what_changed(self):
        day = "2025-06-30"
        self.invoice("2025-06-05", 1000)
        self.book(day)
        with self.assertRaisesRegex(UserError, "Nothing changed"):
            self.book(day)
        self.invoice("2025-06-10", 500)  # comes late
        second = self.book(day)
        self.assertEqual(len(second), 2)
        change = value(500, "EUR", day) - value(500, "EUR", "2025-06-10")
        self.assertEqual(
            Decimal(
                str(
                    second[0]
                    .line_ids.filtered(lambda i: i.account_id == self.receivable)
                    .balance
                )
            ).quantize(CENT),
            change,
        )
        # Another rate: from a loss to a gain, on the right accounts
        self.assertEqual(self.balance(self.gain, day), 0)
        self.assertGreater(self.balance(self.loss, day), 0)
        self.book(day, EUR=0.5)
        self.assertEqual(self.balance(self.receivable, day), 3000)
        self.assertEqual(self.balance(self.loss, day), 0)
        self.assertEqual(
            -self.balance(self.gain, day),
            3000 - value(1000, "EUR", "2025-06-05") - value(500, "EUR", "2025-06-10"),
        )
        self.assertEqual(self.result("2025-07-01"), 0)

    def test_partners(self):
        """Each partner has its own item in the entry, matched with its own reversal"""
        begin, day = "2025-06-05", "2025-06-30"
        amounts = {self.partner_a: 33.33, self.partner_b: 77.77}
        for partner, amount in amounts.items():
            self.partner_a = partner
            partner.property_account_receivable_id = self.receivable
            self.invoice(begin, amount)
        entry, back = self.book(day)
        items = entry.line_ids.filtered(lambda i: i.account_id == self.receivable)
        self.assertEqual(items.partner_id, self.partner_b | next(iter(amounts)))
        for item in items:
            change = value(amounts[item.partner_id], "EUR", day) - value(
                amounts[item.partner_id], "EUR", begin
            )
            self.assertAlmostEqual(item.balance, float(change), delta=0.011)
            self.assertTrue(item.reconciled)
            other = (
                item.matched_debit_ids.debit_move_id
                | item.matched_credit_ids.credit_move_id
            )
            self.assertEqual(other.move_id, back)
            self.assertEqual(other.partner_id, item.partner_id)
        total = sum(Decimal(str(amount)) for amount in amounts.values())
        self.assertEqual(
            self.balance(self.receivable, day) - self.balance(self.receivable, begin),
            value(total, "EUR", day) - self.balance(self.receivable, begin),
        )

    def test_draft_and_reversal(self):
        day = "2025-06-30"
        self.invoice("2025-06-05", 1000)
        entry, back = self.book(day)
        with self.assertRaises(UserError):
            back.button_draft()
        with self.assertRaises(UserError):
            entry._reverse_moves([{"date": day}], cancel=True)
        with self.assertRaises(UserError):
            self.env["account.move.reversal"].with_context(
                active_model="account.move", active_ids=entry.ids
            ).create({"journal_id": entry.journal_id.id, "date": day}).reverse_moves()
        entry.button_draft()
        self.assertFalse(back.exists())
        self.assertEqual(self.result("2025-12-31"), 0)
        self.assertEqual(self.result(day), 0)
        # posted by hand: it is taken back again
        entry.action_post()
        self.assertEqual(entry.reversal_move_ids.date, date(2025, 7, 1))
        self.assertEqual(self.result("2025-07-01"), 0)
        self.assertNotEqual(self.result(day), 0)
        # a draft is replaced
        entry.button_draft()
        new = self.book(day)
        self.assertFalse(entry.exists())
        self.assertEqual(len(new), 2)
        copy = new[0].copy()
        self.assertFalse(copy.pan_revaluation)
        new[0].button_draft()
        new[0].button_cancel()
        self.assertEqual(self.result(day), 0)
        self.assertEqual(len(self.book(day)), 2)

    def test_audit_trail(self):
        self.company.restrictive_audit_trail = True
        self.invoice("2025-06-05", 1000)
        entry, back = self.book("2025-06-30")
        entry.button_draft()
        self.assertEqual(back.state, "cancel")
        self.assertEqual(len(self.book("2025-06-30")), 2)
        self.assertEqual(entry.state, "cancel")
        self.assertEqual(
            self.balance(self.receivable, "2025-06-30"),
            value(1000, "EUR", "2025-06-30"),
        )
        self.assertEqual(self.result("2025-07-01"), 0)

    def test_two_closings_on_two_days(self):
        """The reversal of one day is on the day of the next one"""
        self.invoice("2025-06-05", 1000)
        self.book("2025-06-30")
        self.assertEqual(
            self.balance(self.receivable, "2025-07-01"),
            value(1000, "EUR", "2025-06-05"),
        )
        self.book("2025-07-01")
        self.assertEqual(
            self.balance(self.receivable, "2025-07-01"),
            value(1000, "EUR", "2025-07-01"),
        )
        with self.assertRaisesRegex(UserError, "Nothing changed"):
            self.book("2025-07-01")
        self.assertEqual(self.result("2025-07-02"), 0)

    def test_realized_later_because_of_a_lock(self):
        """Paid in July in euro, July is closed before it is matched: the difference of
        the payment is booked in August."""
        invoice = self.invoice("2025-06-05", 1000)
        self.company.fiscalyear_lock_date = "2025-07-31"
        self.pay(invoice, "2025-08-20", 1000)
        self.company.fiscalyear_lock_date = "2025-08-31"
        self.assertEqual(
            self.report("2025-09-30").line_ids.account_id, self.bank.default_account_id
        )
        july = self.report("2025-07-31")
        self.assertEqual(july.line_ids.amount_currency, 1000)

    def test_locks(self):
        self.invoice("2025-06-05", 1000)
        for field in "fiscalyear_lock_date", "hard_lock_date":
            with self.subTest(field), self.env.cr.savepoint() as savepoint:
                self.company[field] = "2025-06-30"
                with self.assertRaisesRegex(UserError, "is locked"):
                    self.book("2025-06-30")
                # the report still shows it, and the next month is open
                self.assertTrue(self.report("2025-06-30").difference)
                self.assertEqual(len(self.book("2025-07-31")), 2)
                savepoint.rollback()
                self.env.invalidate_all()
        # these are not about an entry without taxes
        self.company.write(
            {
                "tax_lock_date": "2025-06-30",
                "sale_lock_date": "2025-06-30",
                "purchase_lock_date": "2025-06-30",
            }
        )
        self.assertEqual(len(self.book("2025-06-30")), 2)

    def test_branch_and_other_company(self):
        branch = self.env["res.company"].create(
            {"name": "Branch", "parent_id": self.company.id}
        )
        other = self.setup_other_company(name="Second")["company"]
        self.env.user.company_ids |= branch | other
        self.partner_a.with_company(
            branch
        ).property_account_receivable_id = self.receivable
        self.env = self.env(
            context={
                **self.env.context,
                "allowed_company_ids": (self.company + branch + other).ids,
            }
        )
        day, begin = "2025-06-30", "2025-06-05"
        self.invoice(begin, 1000)
        self.invoice(begin, 300, company=branch)
        moves = self.book(day)
        self.assertEqual(len(moves), 4)
        self.assertEqual(moves.company_id, self.company | branch)
        for company, amount in (self.company, 1000), (branch, 300):
            self.assertEqual(
                self.balance(self.receivable, day, company=company),
                value(amount, "EUR", day),
            )
            self.assertEqual(
                self.result(day, company=company),
                value(amount, "EUR", day) - value(amount, "EUR", begin),
            )
            self.assertEqual(self.result("2025-07-01", company=company), 0)
        self.assertFalse(self.report(day, other).line_ids)
        # the branch by itself
        self.assertEqual(
            self.report("2025-07-31", branch).line_ids.amount_currency, 300
        )
        # not in silence without the branch
        with self.assertRaisesRegex(UserError, "Select Branch"):
            self.env["pan.revaluation"].with_context(
                allowed_company_ids=self.company.ids
            ).create({"date": day}).line_ids  # noqa: B018

    def test_company_in_euro(self):
        """Books in euro, rates as the ECB has them: dollars per euro"""
        other = self.setup_other_company(name="Second")["company"]
        other.currency_id = self.eur
        self.env.user.company_ids |= other
        usd = self.env.ref("base.USD")
        self.env["res.currency.rate"].create(
            [
                {
                    "currency_id": usd.id,
                    "name": day,
                    "rate": amount,
                    "company_id": other.id,
                }
                for day, amount in (("2025-06-01", 1.10), ("2025-06-30", 1.25))
            ]
        )
        self.env = self.env(
            context={**self.env.context, "allowed_company_ids": other.ids}
        )
        self.invoice("2025-06-05", 1100, usd, "in_invoice", other)
        report = self.report("2025-06-30", other)
        self.assertEqual(report.rate_ids.mapped("rate"), [1.25])
        self.assertEqual(report.rate_ids.date, date(2025, 6, 30))
        self.assertEqual(report.line_ids.mapped("booked"), [-1000])
        self.assertEqual(report.line_ids.mapped("value"), [-880])
        self.assertEqual(report.difference, 120)
        entry = self.book("2025-06-30", other)[0]
        self.assertEqual(entry.company_id, other)
        self.assertEqual(sorted(entry.line_ids.mapped("balance")), [-120, 120])

    def test_no_rate(self):
        self.env["res.currency.rate"].search(
            [("currency_id", "=", self.gbp.id)]
        ).unlink()
        self.invoice("2025-06-05", 100, self.gbp)
        report = self.report("2025-06-30")
        self.assertEqual(report.rate_ids.rate, 0)
        self.assertFalse(report.rate_ids.date)
        self.assertEqual(report.difference, 0)
        with self.assertRaisesRegex(UserError, "rate of GBP"):
            report.action_book()
        report.rate_ids.rate = 0.8
        self.assertEqual(report.line_ids.value, 125)

    def test_draft_does_not_count(self):
        self.invoice("2025-06-05", 1000).button_draft()
        self.assertFalse(self.report("2025-06-30").line_ids)
        with self.assertRaisesRegex(UserError, "no difference"):
            self.book("2025-06-30")

    def test_screen_items_and_files(self):
        invoice = self.invoice("2025-06-05", 1000)
        self.pay(invoice, "2025-06-10", 250)
        self.pay(invoice, "2025-07-15", 750)
        action = self.env["pan.revaluation"].action_open()
        with Form(self.env["pan.revaluation"].browse(action["res_id"])) as form:
            form.date = "2025-06-30"
            with form.rate_ids.edit(0) as line:
                line.rate = 0.5
            self.assertEqual(form.line_ids._records[-1]["rate"], 0.5)
        report = form.record
        row = report.line_ids.filtered(lambda i: i.account_id == self.receivable)
        self.assertEqual((row.amount_currency, row.value), (750, 1500))
        action = row.action_items()
        items = (
            self.env["account.move.line"]
            .with_context(**action["context"])
            .search(action["domain"])
        )
        self.assertEqual(items.move_id, invoice)
        self.assertEqual(items.pan_open_currency, 750)
        self.assertEqual(items.pan_open_value, 1500)
        self.assertAlmostEqual(items.pan_open_booked, row.booked, 2)
        self.assertAlmostEqual(items.pan_open_difference, row.difference, 2)
        self.assertEqual(items.amount_residual, 0)  # of today
        name = "pan_accounting_currency_revaluation.report_revaluation"
        html = (
            self.env["ir.actions.report"]
            ._render_qweb_html(name, report.ids)[0]
            .decode()
        )
        self.assertIn("1,500.00", html)
        xlsx = report.action_export()
        self.assertEqual(xlsx["report_type"], "xlsx")
        content = self.env["ir.actions.report"]._render_xlsx(
            xlsx["report_name"], report.ids, {}
        )[0]
        cells = [
            cell.value
            for line in openpyxl.load_workbook(io.BytesIO(content)).active
            for cell in line
        ]
        self.assertIn(1500, cells)

    def test_roles(self):
        self.invoice("2025-06-05", 1000)
        users = {
            group: new_test_user(
                self.env,
                group,
                f"account.group_account_{group}",
                company_id=self.company.id,
                company_ids=[Command.set(self.company.ids)],
            )
            for group in ("invoice", "readonly", "user", "manager")
        }
        Report = self.env["pan.revaluation"]
        with self.assertRaises(AccessError):
            Report.with_user(users["invoice"]).create({"date": "2025-06-30"})
        report = Report.with_user(users["readonly"]).create({"date": "2025-06-30"})
        self.assertTrue(report.line_ids)
        for method in report.action_book, report.line_ids.action_exclude:
            with self.assertRaises(AccessError):
                method()
        report = Report.with_user(users["user"]).create({"date": "2025-06-30"})
        report.action_book()
        booked = self.env["account.move"].search([("pan_revaluation", "=", True)])
        self.assertEqual(booked.mapped("create_uid"), users["user"])
        self.assertEqual(booked.reversed_entry_id | booked.reversal_move_ids, booked)
        self.assertEqual(len(booked), 2)
        report.line_ids.action_exclude()
        self.assertTrue(report.line_ids.excluded)
        report.line_ids.action_include()
        report = Report.with_user(users["manager"]).create({"date": "2025-06-30"})
        with self.assertRaisesRegex(UserError, "Nothing changed"):
            report.action_book()

    def test_settings(self):
        journal = self.env["account.journal"].create(
            {"name": "Closing", "type": "general", "code": "CLO"}
        )
        gain = self.gain.copy()
        settings = self.env["res.config.settings"].create({})
        settings.write(
            {
                "pan_revaluation_journal_id": journal.id,
                "pan_revaluation_income_account_id": gain.id,
            }
        )
        settings.execute()
        report = self.report("2025-06-30")
        self.assertEqual(report.journal_id, journal)
        self.assertEqual(report.income_account_id, gain)
        self.assertEqual(report.expense_account_id, self.loss)

    def test_two_credit_notes_of_one_invoice(self):
        """Posted together. Odoo gives the invoice once and the credit notes both."""
        invoice = self.invoice("2025-06-05", 1000)
        reversal = {"journal_id": invoice.journal_id.id, "reason": "Too much"}
        notes = self.env["account.move"]
        for _number in range(2):
            wizard = (
                self.env["account.move.reversal"]
                .with_context(active_model="account.move", active_ids=invoice.ids)
                .create(reversal)
            )
            wizard.refund_moves()
            notes |= wizard.new_move_ids
        notes.action_post()
        self.assertEqual(set(notes.mapped("state")), {"posted"})

    def test_items_of_another_company(self):
        """A line can be made for any company, so the button looks again"""
        user = new_test_user(
            self.env,
            "reval_other",
            "account.group_account_user",
            company_id=self.company.id,
            company_ids=[Command.set(self.company.ids)],
        )
        other = self.setup_other_company(name="Other")["company"]
        report = (
            self.env["pan.revaluation"].with_user(user).create({"date": "2025-06-30"})
        )
        line = report.line_ids.create(
            {
                "revaluation_id": report.id,
                "company_id": other.id,
                "account_id": self.receivable.id,
                "currency_id": self.eur.id,
            }
        )
        with self.assertRaises(AccessError):
            line.action_items()
