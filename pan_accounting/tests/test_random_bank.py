# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""Random bank lines against random invoices, in every mix of currencies: the bank keeps the
amount of the statement, the invoice what is still open, and undoing leaves no trace."""

import random
from datetime import timedelta

from odoo import Command, fields
from odoo.tests import tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


@tagged("post_install", "-at_install")
class TestRandomBank(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        cls.today = fields.Date.context_today(cls.company)
        cls.own = cls.company.currency_id
        cls.usd = cls.setup_other_currency("CHF", rates=[("2016-01-01", 2.0)])
        cls.env["res.currency.rate"].create(
            {
                "name": cls.today - timedelta(days=5),
                "rate": 1.6,
                "currency_id": cls.usd.id,
                "company_id": cls.company.id,
            }
        )
        cls.banks = {
            cls.own: cls.company_data["default_journal_bank"],
            cls.usd: cls.env["account.journal"].create(
                {
                    "name": "Bank CHF",
                    "code": "BCHF",
                    "type": "bank",
                    "currency_id": cls.usd.id,
                    "company_id": cls.company.id,
                }
            ),
        }

    def invoice(self, amount, currency, days, move_type="out_invoice"):
        day = self.today - timedelta(days=days)
        move = self.env["account.move"].create(
            {
                "move_type": move_type,
                "partner_id": self.partner_a.id,
                "currency_id": currency.id,
                "invoice_date": day,
                "date": day,
                "invoice_payment_term_id": False,
                "invoice_line_ids": [
                    Command.create({"name": "A", "price_unit": amount, "tax_ids": []})
                ],
            }
        )
        move.action_post()
        return move

    def items(self, move):
        return move.line_ids.filtered(lambda ln: ln.display_type == "payment_term")

    def bank_line(self, amount, journal, **vals):
        return self.env["account.bank.statement.line"].create(
            {
                "journal_id": journal.id,
                "date": self.today,
                "payment_ref": "Transfer",
                "partner_id": self.partner_a.id,
                "amount": amount,
                **vals,
            }
        )

    def check(self, line, what):
        move = line.move_id
        self.assertEqual(move.state, "posted", what)
        self.assertAlmostEqual(sum(move.line_ids.mapped("balance")), 0, 2, what)
        bank = move.line_ids.filtered(
            lambda ln: ln.account_id == line.journal_id.default_account_id
        )
        self.assertAlmostEqual(
            sum(bank.mapped("amount_currency")), line.amount, 2, what
        )

    def test_every_mix(self):
        for seed in range(60):
            rnd = random.Random(seed)
            currency = rnd.choice([self.own, self.usd])
            bank_currency = rnd.choice([self.own, self.usd])
            sign = rnd.choice([1, -1])
            days = rnd.choice([0, 0, 20])
            amount = round(rnd.uniform(1, 5000), 2)
            invoice = self.invoice(
                amount, currency, days, "out_invoice" if sign > 0 else "in_invoice"
            )
            part = rnd.choice([1, 1, 0.4, 1.3])
            paid = currency.round(amount * part)
            journal = self.banks[bank_currency]
            vals = {}
            if currency == bank_currency:
                bank_amount = paid
            else:
                bank_amount = currency._convert(
                    paid, bank_currency, self.company, self.today
                )
                if rnd.random() < 0.6:
                    vals = {
                        "foreign_currency_id": currency.id,
                        "amount_currency": sign * paid,
                    }
            what = (
                f"{seed}: {currency.name} by {bank_currency.name} {part} {days} {vals}"
            )
            line = self.bank_line(sign * bank_amount, journal, **vals)
            line._add_account_move_line(self.items(invoice))
            if not line.can_reconcile:
                self.fail(f"{what} cannot be reconciled")
            line.reconcile_bank_line()
            self.check(line, what)
            exact = currency == bank_currency or vals
            left = max(0.0, amount - paid) if exact else None
            if exact:
                self.assertAlmostEqual(invoice.amount_residual, left, 2, what)
            else:
                self.assertAlmostEqual(
                    invoice.amount_residual,
                    max(0.0, amount - paid),
                    delta=0.05,
                    msg=what,
                )
            if part >= 1 and exact:
                self.assertTrue(self.items(invoice).reconciled, what)
                self.assertAlmostEqual(self.items(invoice).amount_residual, 0, 2, what)
            if days == 0:
                exchange = self.items(invoice).matched_credit_ids.exchange_move_id
                exchange |= self.items(invoice).matched_debit_ids.exchange_move_id
                total = sum(abs(ln.balance) for ln in exchange.line_ids)
                self.assertLess(total, 0.05, f"{what}: a difference at the same rate")
            line.unreconcile_bank_line()
            self.assertAlmostEqual(invoice.amount_residual, amount, 2, what)
            self.assertFalse(line.is_reconciled, what)
            self.check(line, what)
