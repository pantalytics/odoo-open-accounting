# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""The return against amounts worked out from the invoices as they were typed in, and
against the journal items by SQL."""

import io
from datetime import date
from decimal import Decimal
from unittest.mock import Mock, patch

import requests
from freezegun import freeze_time
from openpyxl import load_workbook
from psycopg2 import IntegrityError

from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, new_test_user, tagged
from odoo.tools import mute_logger

from odoo.addons.pan_accounting.locking import wait_for
from odoo.addons.pan_accounting_oss.models import pan_oss_return

from .common import Q1, Q2, Q3, OssCommon, cents

ASK = "odoo.addons.pan_accounting_oss.models.pan_oss_return.requests.get"


@tagged("post_install", "-at_install")
@freeze_time("2026-10-15")
class TestOssReturn(OssCommon):
    # --- One quarter -------------------------------------------------------------------

    def test_a_quarter(self):
        de19, de7, be = self.oss("DE", 19), self.oss("DE", 7), self.oss("BE", 21)
        self.sell(date(2026, 1, 1), "DE", (self.goods, 100.05, de19))
        self.sell(date(2026, 2, 14), "DE", (self.goods, 33.33, de19))
        self.sell(date(2026, 3, 31), "DE", (self.goods, 80, de7))
        self.sell(date(2026, 3, 1), "BE", (self.service, 45.10, be))
        self.sell(date(2025, 12, 31), "DE", (self.goods, 999, de19))
        self.sell(date(2026, 4, 1), "DE", (self.goods, 999, de19))
        self.sell(date(2026, 2, 1), "DE", (self.goods, 999, de19), post=False)
        ret = self.ret(Q1)
        de_vat = round(cents("19.0095") + cents("6.3327"), 2)
        self.assertEqual(
            self.lines(ret),
            [
                ("BE", "services", False, "standard", 21, 45.10, cents("9.471")),
                ("DE", "goods", "NL", "standard", 19, 133.38, de_vat),
                ("DE", "goods", "NL", "reduced", 7, 80.0, 5.6),
            ],
        )
        self.assertEqual(ret.amount_due, round(9.47 + de_vat + 5.6, 2))
        self.assertEqual(
            ret.amount_due,
            round(self.booked_vat(self.company, Q1, date(2026, 3, 31)), 2),
        )
        self.assertFalse(ret.problems)
        self.assertIn("Draft invoices", ret.warnings)
        self.assertEqual(ret.date_due, date(2026, 4, 30))
        self.assertEqual(ret.reference, "NL/000099998B57/Q1.2026")
        # Twice the same
        before = self.lines(ret)
        ret.action_update()
        self.assertEqual(self.lines(ret), before)

    def test_goods_and_services_on_one_invoice(self):
        """One amount of VAT for two kinds: shared, and not a cent lost"""
        de = self.oss("DE", 19)
        self.sell(
            date(2026, 1, 5),
            "DE",
            (self.goods, 10.01, de),
            (self.service, 20.02, de),
            (self.goods, 3.33, de),
        )
        ret = self.ret(Q1)
        total = cents(Decimal("33.36") * Decimal("0.19"))
        self.assertEqual(sum(ret.line_ids.mapped("vat")), total)
        goods, services = ret.line_ids.sorted("supply")
        self.assertEqual((goods.base, services.base), (13.34, 20.02))
        self.assertEqual(
            goods.vat, cents(Decimal("6.34") * Decimal("13.34") / Decimal("33.36"))
        )

    def test_the_default_is_the_next_quarter(self):
        form = Form(self.env["pan.oss.return"])
        self.assertEqual((form.year, form.quarter), (2026, "3"))
        self.ret(Q1)
        form = Form(self.env["pan.oss.return"])
        self.assertEqual((form.year, form.quarter), (2026, "2"))

    def test_nothing_sold(self):
        """A nil return is filed too, and makes no entry"""
        ret = self.ret(Q1)
        self.assertFalse(ret.line_ids)
        ret.action_file()
        self.assertEqual((ret.state, ret.amount_due), ("filed", 0))
        self.assertFalse(ret.move_id)
        self.assertFalse(ret.payment_state)
        ret.action_draft()
        self.assertEqual(ret.state, "draft")

    # --- Filed, the entry and the payment ------------------------------------------------

    def test_the_entry_empties_the_vat_account(self):
        de, be = self.oss("DE", 19), self.oss("BE", 21)
        self.sell(date(2026, 1, 5), "DE", (self.goods, 100, de))
        self.sell(date(2026, 1, 6), "BE", (self.goods, 200, be))
        ret = self.ret(Q1)
        ret.action_file()
        move = ret.move_id
        self.assertEqual((move.state, move.date), ("posted", date(2026, 3, 31)))
        account = self.env.ref(f"l10n_eu_oss.oss_tax_account_company_{self.company.id}")
        payable = de.tax_group_id.tax_payable_account_id
        self.assertEqual(
            self.items(move), sorted([(account.code, 61.0), (payable.code, -61.0)])
        )
        item = ret.payable_item_id
        self.assertEqual(item.date_maturity, date(2026, 4, 30))
        self.assertEqual(item.name, "NL/000099998B57/Q1.2026")
        self.env.flush_all()
        self.env.cr.execute(
            """SELECT SUM(balance) FROM account_move_line
                WHERE account_id = %s AND parent_state = 'posted'""",
            [account.id],
        )
        self.assertEqual(self.env.cr.fetchone()[0], 0)
        # Its own entry is on no return
        ret2 = self.ret(Q2)
        self.assertFalse(ret2.line_ids | ret2.correction_ids)

    def test_the_tax_office(self):
        """The debt has the contact of the tax closing, also on a return without one"""
        if "pan_tax_office_id" not in self.company._fields:
            self.skipTest("Needs pan_accounting_tax_closing")
        office, other = self.env["res.partner"].create(
            [{"name": "Belastingdienst"}, {"name": "Central Unit"}]
        )
        self.sell(date(2026, 1, 5), "DE", (self.goods, 100, self.oss("DE", 19)))
        ret = self.ret(Q1)
        self.assertFalse(ret.partner_id)
        self.company.pan_tax_office_id = office
        ret.action_file()
        self.assertEqual(ret.payable_item_id.partner_id, office)
        ret.action_draft()
        ret.partner_id = other
        ret.action_file()
        self.assertEqual(ret.payable_item_id.partner_id, other)
        self.assertEqual(self.ret(Q2).partner_id, other)

    def pay(self, ret, amount, day=date(2026, 4, 20)):
        """What the bank statement books when the line is matched"""
        payable = ret.payable_item_id.account_id
        bank = self.company_data["default_journal_bank"]
        move = self.env["account.move"].create(
            {
                "journal_id": bank.id,
                "date": day,
                "line_ids": [
                    Command.create({"account_id": payable.id, "debit": amount}),
                    Command.create(
                        {"account_id": bank.default_account_id.id, "credit": amount}
                    ),
                ],
            }
        )
        move.action_post()
        items = move.line_ids.filtered(lambda item: item.account_id == payable)
        (items | ret.payable_item_id).reconcile()
        return items

    def test_paid_by_the_bank(self):
        self.sell(date(2026, 1, 5), "DE", (self.goods, 100, self.oss("DE", 19)))
        ret = self.ret(Q1)
        self.assertFalse(ret.payment_state)
        ret.action_file()
        self.assertEqual(ret.payment_state, "not_paid")
        first = self.pay(ret, 9)
        self.assertEqual(ret.payment_state, "partial")
        second = self.pay(ret, 10)
        self.assertEqual(ret.payment_state, "paid")
        with self.assertRaisesRegex(UserError, "Unreconcile"):
            ret.action_draft()
        (first | second).remove_move_reconcile()
        self.assertEqual(ret.payment_state, "not_paid")
        ret.action_draft()
        self.assertFalse(ret.move_id)

    def test_filed_does_not_change(self):
        move = self.sell(date(2026, 1, 5), "DE", (self.goods, 100, self.oss("DE", 19)))
        ret = self.ret(Q1)
        ret.action_file()
        for change in (
            lambda: ret.write({"year": 2025}),
            lambda: ret.action_update(),
            lambda: ret.unlink(),
            lambda: ret.line_ids.write({"vat": 1}),
            lambda: ret.line_ids.unlink(),
            lambda: ret.action_file(),
            lambda: move.button_draft(),
            lambda: move.button_cancel(),
            lambda: ret.move_id.button_draft(),
            lambda: ret.move_id._reverse_moves(),
            lambda: ret.move_id.unlink(),
        ):
            with self.assertRaises(UserError):
                change()
        entry = ret.move_id
        ret.action_draft()
        self.assertIn(entry.exists().state, (False, "cancel"))
        move.button_draft()
        move.button_cancel()
        ret.action_update()
        self.assertFalse(ret.line_ids)
        ret.unlink()

    def test_not_before_the_quarter_is_over(self):
        ret = self.ret(date(2026, 10, 1))
        with self.assertRaisesRegex(UserError, "can be filed after"):
            ret.action_file()

    def test_one_after_the_other(self):
        first, second = self.ret(Q1), self.ret(Q2)
        with self.assertRaisesRegex(UserError, "File OSS Q1.2026 first"):
            second.action_file()
        first.action_file()
        second.action_file()
        with self.assertRaisesRegex(UserError, "Set OSS Q2.2026 back to draft first"):
            first.action_draft()

    def test_changed_after_the_update(self):
        de = self.oss("DE", 19)
        self.sell(date(2026, 1, 5), "DE", (self.goods, 100, de))
        ret = self.ret(Q1)
        self.sell(date(2026, 1, 6), "DE", (self.goods, 100, de))
        with self.assertRaisesRegex(UserError, "Press Update"):
            ret.action_file()
        ret.action_update()
        ret.action_file()
        self.assertEqual(ret.amount_due, 38)

    def test_once_per_quarter(self):
        ret = self.ret(Q1)
        with (
            mute_logger("odoo.sql_db"),
            self.assertRaises(IntegrityError),
            self.cr.savepoint(),
        ):
            self.ret(Q1)
        copy = ret.copy()
        self.assertEqual((copy.date_from, copy.state), (Q2, "draft"))
        self.assertFalse(copy.line_ids | copy.correction_ids)

    def test_another_quarter_starts_empty(self):
        self.sell(date(2026, 1, 5), "DE", (self.goods, 100, self.oss("DE", 19)))
        ret = self.ret(Q1)
        ret.quarter = "2"
        self.assertFalse(ret.line_ids | ret.correction_ids)
        self.assertFalse(ret.date_update)
        self.assertEqual(ret.reference, "NL/000099998B57/Q2.2026")

    def test_locked_period(self):
        """The entry goes to the first open day, and the return keeps its own quarter"""
        self.sell(date(2026, 1, 5), "DE", (self.goods, 100, self.oss("DE", 19)))
        ret = self.ret(Q1)
        self.company.fiscalyear_lock_date = date(2026, 4, 30)
        ret.action_file()
        self.assertEqual(ret.move_id.date, date(2026, 5, 1))
        ret.action_draft()
        self.company.hard_lock_date = date(2026, 5, 31)
        ret.action_file()
        self.assertEqual(ret.move_id.date, date(2026, 6, 1))
        self.assertEqual(ret.amount_due, 19)

    def test_locked_taxes(self):
        self.sell(date(2026, 1, 5), "DE", (self.goods, 100, self.oss("DE", 19)))
        self.company.tax_lock_date = date(2026, 3, 31)
        ret = self.ret(Q1)
        ret.action_file()
        self.assertEqual(ret.move_id.state, "posted")

    # --- Corrections -------------------------------------------------------------------

    def test_credit_note_of_an_earlier_quarter(self):
        de, be = self.oss("DE", 19), self.oss("BE", 21)
        sale = self.sell(date(2026, 2, 5), "DE", (self.goods, 100, de))
        self.sell(date(2026, 2, 6), "BE", (self.goods, 100, be))
        first = self.ret(Q1)
        first.action_file()
        self.credit(sale, date(2026, 5, 2), 40)
        self.sell(date(2026, 5, 3), "DE", (self.goods, 10, de))
        ret = self.ret(Q2)
        self.assertEqual(self.corrections(ret), [("Q1.2026", "DE", -7.6)])
        self.assertEqual(
            self.lines(ret), [("DE", "goods", "NL", "standard", 19, 10, 1.9)]
        )
        # The country owes more than it gets: it pays that back itself, nothing to pay
        self.assertEqual((ret.amount_due, ret.amount_refund), (0, 5.7))
        self.assertEqual(ret.country_ids.balance, -5.7)
        ret.action_file()
        self.assertEqual(sum(ret.move_id.line_ids.mapped("debit")), 5.7)
        receivable = de.tax_group_id.tax_receivable_account_id
        self.assertIn((receivable.code, 5.7), self.items(ret.move_id))
        # Reported once
        self.assertFalse(self.ret(Q3).correction_ids)

    def test_a_country_in_the_red_does_not_lower_another(self):
        de, be = self.oss("DE", 19), self.oss("BE", 21)
        sale = self.sell(date(2026, 2, 5), "DE", (self.goods, 100, de))
        self.ret(Q1).action_file()
        self.credit(sale, date(2026, 4, 2))
        self.sell(date(2026, 4, 3), "BE", (self.goods, 100, be))
        ret = self.ret(Q2)
        self.assertEqual((ret.amount_due, ret.amount_refund), (21, 19))
        ret.action_file()
        self.assertEqual(ret.payable_item_id.balance, -21)

    def test_late_invoice(self):
        """Typed in after the return was filed, with a date before it"""
        de = self.oss("DE", 19)
        self.sell(date(2026, 1, 5), "DE", (self.goods, 100, de))
        self.ret(Q1).action_file()
        late = self.sell(date(2026, 3, 30), "DE", (self.goods, 50, de))
        ret = self.ret(Q2)
        self.assertEqual(self.corrections(ret), [("Q1.2026", "DE", 9.5)])
        self.assertEqual(ret.correction_ids.move_ids, late)
        ret.action_file()
        self.assertEqual(ret.amount_due, 9.5)
        with self.assertRaisesRegex(UserError, "Make a credit note"):
            late.button_draft()
        # And the correction of a correction
        self.credit(late, date(2026, 7, 1), 20)
        self.assertEqual(self.corrections(self.ret(Q3)), [("Q1.2026", "DE", -3.8)])

    def test_supply_date(self):
        """An invoice of April for goods of March, and a credit note without its invoice"""
        de = self.oss("DE", 19)
        self.sell(date(2026, 1, 5), "DE", (self.goods, 100, de))
        self.ret(Q1).action_file()
        self.sell(
            date(2026, 4, 2), "DE", (self.goods, 10, de), pan_oss_date=date(2026, 3, 31)
        )
        loose = self.sell(date(2026, 4, 3), "DE", (self.goods, 30, de), refund=True)
        ret = self.ret(Q2)
        self.assertIn("less than zero", ret.problems)
        self.assertIn(loose.name, ret.problems)
        with self.assertRaisesRegex(UserError, "less than zero"):
            ret.action_file()
        loose.pan_oss_date = date(2026, 2, 1)
        ret.action_update()
        self.assertFalse(ret.problems)
        self.assertFalse(ret.line_ids)
        self.assertEqual(self.corrections(ret), [("Q1.2026", "DE", -3.8)])

    def test_credit_note_in_the_same_quarter(self):
        sale = self.sell(date(2026, 1, 5), "DE", (self.goods, 100, self.oss("DE", 19)))
        self.credit(sale, date(2026, 3, 5), 40)
        ret = self.ret(Q1)
        self.assertEqual((ret.line_ids.base, ret.line_ids.vat), (60, 11.4))
        self.assertFalse(ret.correction_ids)

    def test_credit_note_before_its_quarter_is_filed(self):
        """Written in the second quarter, seen before the first is filed: the first return
        stays what it was at its last day"""
        sale = self.sell(date(2026, 1, 5), "DE", (self.goods, 100, self.oss("DE", 19)))
        self.credit(sale, date(2026, 4, 5))
        first = self.ret(Q1)
        self.assertEqual(first.amount_due, 19)
        first.action_file()
        self.assertEqual(self.corrections(self.ret(Q2)), [("Q1.2026", "DE", -19)])

    def test_before_the_first_return(self):
        """What was filed with another program stays there. Only a credit note is new."""
        de = self.oss("DE", 19)
        old = self.sell(date(2025, 11, 5), "DE", (self.goods, 100, de))
        self.assertFalse(self.ret(Q1).correction_ids)
        self.credit(old, date(2026, 2, 5), 10)
        ret = self.env["pan.oss.return"].search([])
        ret.action_update()
        self.assertEqual(self.corrections(ret), [("Q4.2025", "DE", -1.9)])

    def test_more_than_three_years_ago(self):
        de = self.oss("DE", 19)
        old = self.sell(date(2023, 3, 5), "DE", (self.goods, 100, de))
        young = self.sell(date(2023, 8, 5), "DE", (self.goods, 100, de))
        # On 15 October 2026: Q1.2023 was due 30 April 2023, Q3.2023 on 31 October 2023
        note = self.credit(old, date(2026, 9, 5))
        self.credit(young, date(2026, 9, 5))
        ret = self.ret(Q3)
        self.assertEqual(self.corrections(ret), [("Q3.2023", "DE", -19)])
        self.assertIn("Q1.2023 is more than three years ago", ret.warnings)
        self.assertIn(note.name, ret.warnings)

    def test_quarter_without_a_return(self):
        de = self.oss("DE", 19)
        self.ret(Q1).action_file()
        self.sell(date(2026, 5, 5), "DE", (self.goods, 100, de))
        ret = self.ret(Q3)
        self.assertFalse(ret.correction_ids)
        self.assertIn("There is no return for Q2.2026", ret.warnings)

    # --- Other currencies ----------------------------------------------------------------

    def foreign(self, name, rate):
        currency = self.env.ref(f"base.{name}")
        currency.active = True
        currency.rate_ids.unlink()
        self.env["res.currency.rate"].create(
            {
                "currency_id": currency.id,
                "name": date(2023, 1, 1),
                "rate": rate,
                "company_id": self.company.id,
            }
        )
        return currency

    def answer(self, text):
        return Mock(text=text, raise_for_status=Mock())

    def test_rate_of_the_last_day(self):
        """The books have the rate of the invoice, the return that of the last day of the
        quarter. The difference is an exchange difference."""
        sek, se = self.foreign("SEK", 10), self.oss("SE", 25)
        sale = self.sell(
            date(2026, 2, 5), "SE", (self.goods, 1000, se), currency_id=sek.id
        )
        ret = self.ret(Q1)
        self.assertIn("SEK", ret.problems)
        self.assertEqual(ret.amount_due, 0)
        with self.assertRaisesRegex(UserError, "exchange rate"):
            ret.action_file()
        text = "KEY,CURRENCY,TIME_PERIOD,OBS_VALUE\nx,SEK,2026-04-02,12\nx,SEK,2026-03-31,11\n"
        with patch(ASK, return_value=self.answer(text)) as ask:
            ret.action_get_rates()
        self.assertEqual(ask.call_args.args[0].split("/")[-1], "D.SEK.EUR.SP00.A")
        self.assertEqual(
            ask.call_args.kwargs["params"],
            {
                "startPeriod": "2026-03-31",
                "endPeriod": "2026-04-10",
                "format": "csvdata",
            },
        )
        self.assertEqual(
            (ret.rate_ids.rate, ret.rate_ids.published), (11, date(2026, 3, 31))
        )
        self.assertFalse(ret.problems)
        self.assertEqual(ret.line_ids.base, cents(Decimal(1000) / 11))
        self.assertEqual(ret.amount_due, cents(Decimal(250) / 11))
        ret.action_file()
        booked = self.booked_vat(self.company, Q1, date(2026, 3, 31))
        self.assertEqual(booked, 25)
        gain = self.company.income_currency_exchange_account_id
        self.assertIn((gain.code, round(22.73 - 25, 2)), self.items(ret.move_id))
        # A credit note later has the rate of the quarter it corrects, without asking again
        self.credit(sale, date(2026, 5, 5), 400)
        second = self.ret(Q2)
        self.assertFalse(second.rate_ids)
        self.assertEqual(
            self.corrections(second), [("Q1.2026", "SE", -cents(Decimal(100) / 11))]
        )

    def test_the_bank_has_no_rate(self):
        self.sell(
            date(2026, 2, 5),
            "SE",
            (self.goods, 1000, self.oss("SE", 25)),
            currency_id=self.foreign("SEK", 10).id,
        )
        ret = self.ret(Q1)
        for answer in (
            {"side_effect": requests.ConnectionError()},
            {"return_value": self.answer("<html>")},
            {"return_value": self.answer("TIME_PERIOD,OBS_VALUE\n")},
        ):
            with patch(ASK, **answer), self.assertRaises(UserError):
                ret.action_get_rates()
        with Form(ret) as form, form.rate_ids.edit(0) as line:
            line.rate = 10
        self.assertEqual(ret.amount_due, 25)

    def test_company_in_another_currency(self):
        """The return is in euros, the books are not"""
        company = self.company_data["company"]
        sek = self.env.ref("base.SEK")
        sek.active = True
        self.env.cr.execute(
            "UPDATE res_company SET currency_id = %s WHERE id = %s",
            (sek.id, company.id),
        )
        self.env.invalidate_all()
        euro = self.env.ref("base.EUR")
        euro.rate_ids.unlink()
        self.env["res.currency.rate"].create(
            {"currency_id": euro.id, "name": "2023-01-01", "rate": 0.1}
        )
        de = self.oss("DE", 19)
        self.sell(date(2026, 2, 5), "DE", (self.goods, 1000, de), currency_id=sek.id)
        self.sell(date(2026, 2, 6), "DE", (self.goods, 100, de), currency_id=euro.id)
        ret = self.ret(Q1)
        ret.rate_ids.rate = 11
        self.assertEqual(ret.amount_due, cents(Decimal(190) / 11 + 19))
        self.assertEqual(ret.line_ids.base, cents(Decimal(1000) / 11 + 100))
        ret.action_file()
        item = ret.payable_item_id
        self.assertEqual((item.currency_id, item.amount_currency), (euro, -36.27))
        self.assertEqual(item.balance, -cents(Decimal("36.27") * 11))
        self.assertAlmostEqual(sum(ret.move_id.line_ids.mapped("balance")), 0, 6)

    # --- Companies -----------------------------------------------------------------------

    def test_branches(self):
        """A branch without a VAT number is on the return of its company, one with a number
        makes its own"""
        self.company.child_ids = [
            Command.create({"name": "Shop A"}),
            Command.create({"name": "Shop B", "vat": "NL123456782B90"}),
        ]
        self.cr.precommit.run()
        a, b = self.company.child_ids
        self.env.user.company_ids |= a | b
        de = self.oss("DE", 19)
        self.sell(date(2026, 1, 5), "DE", (self.goods, 100, de))
        self.sell(date(2026, 1, 5), "DE", (self.goods, 10, de), company=a)
        self.sell(date(2026, 1, 5), "DE", (self.goods, 1000, de), company=b)
        ret, own = self.ret(Q1), self.ret(Q1, b)
        self.assertEqual((ret.amount_due, own.amount_due), (20.9, 190))
        self.assertEqual(
            round(ret.amount_due + own.amount_due, 2),
            self.booked_vat(self.company | a | b, Q1, date(2026, 3, 31)),
        )
        Return = self.env["pan.oss.return"]
        self.assertEqual(Return.with_company(a).new({}).company_id, self.company)
        self.assertEqual(Return.with_company(b).new({}).company_id, b)
        ret.action_file()
        self.assertEqual(ret.move_id.company_id, self.company)

    def test_roles_and_companies(self):
        de = self.oss("DE", 19)
        self.sell(date(2026, 1, 5), "DE", (self.goods, 100, de))
        ret = self.ret(Q1)

        def user(login, group):
            return new_test_user(
                self.env,
                login,
                f"base.group_user,account.{group}",
                company_id=self.company.id,
                company_ids=[Command.set(self.company.ids)],
            )

        keeper = user("oss_keeper", "group_account_user")
        reader = user("oss_reader", "group_account_readonly")
        seller = user("oss_seller", "group_account_invoice")
        self.assertEqual(ret.with_user(reader).amount_due, 19)
        for deny in (
            lambda: ret.with_user(reader).action_update(),
            lambda: ret.with_user(reader).action_file(),
            lambda: ret.with_user(seller).read(["name"]),
        ):
            with self.assertRaises(AccessError):
                deny()
        ret.with_user(keeper).action_update()
        ret.with_user(keeper).action_file()
        self.assertEqual(ret.state, "filed")
        # Who makes invoices may not see returns, but is stopped by one that is filed
        sale = ret.line_ids.move_ids
        with self.assertRaisesRegex(UserError, "Make a credit note"):
            sale.with_user(seller).button_draft()
        self.sell(date(2026, 5, 5), "DE", (self.goods, 1, de), post=False).with_user(
            seller
        ).action_post()
        with self.assertRaisesRegex(UserError, "with the buttons only"):
            ret.with_user(keeper).state = "draft"
        ret.with_user(keeper).action_draft()
        other = self.env["res.company"].create({"name": "Other"})
        stranger = new_test_user(
            self.env,
            "oss_stranger",
            "base.group_user,account.group_account_user",
            company_id=other.id,
            company_ids=[Command.set(other.ids)],
        )
        for model in ("return", "return.line", "return.country"):
            found = self.env[f"pan.oss.{model}"].with_user(stranger).search([])
            self.assertFalse(found, model)

    def test_two_people_file_at_once(self):
        """The second waits for a lock, and then sees that it is filed"""
        self.sell(date(2026, 1, 5), "DE", (self.goods, 100, self.oss("DE", 19)))
        ret = self.ret(Q1)
        locked = []

        def lock(records):
            locked.append(records.ids)
            wait_for(records)
            # What the other did while this one waited
            self.env.cr.execute(
                "UPDATE pan_oss_return SET state = 'filed' WHERE id = %s", [ret.id]
            )

        with (
            patch.object(pan_oss_return, "wait_for", lock),
            self.assertRaisesRegex(UserError, "filed already"),
        ):
            ret.action_file()
        self.assertEqual(locked, [ret.ids])
        self.assertFalse(ret.move_id)

    # --- What to look at -----------------------------------------------------------------

    def test_wrong_rate(self):
        """The map of Odoo still makes a tax of 22% for Estonia, that had 24% by then"""
        old, new = self.oss("DE", 19), self.oss("BE", 21)
        old.amount = 16
        sale = self.sell(date(2026, 1, 5), "DE", (self.goods, 100, old))
        self.sell(date(2026, 1, 5), "BE", (self.goods, 100, new))
        ret = self.ret(Q1)
        line = next(x for x in ret.warnings.split("\n") if "has 19%, 7%" in x)
        self.assertIn(sale.name, line)
        self.assertNotIn("Belgium has", ret.warnings)
        self.assertEqual(ret.line_ids[1].rate_type, "standard")

    def test_customer_with_a_vat_number(self):
        partner = self.buyer("BE", vat="BE0477472701")
        sale = self.sell(
            date(2026, 1, 5),
            "BE",
            (self.goods, 100, self.oss("BE", 21)),
            partner=partner,
        )
        self.assertIn(f"customer with a VAT number: {sale.name}", self.ret(Q1).warnings)

    def test_threshold(self):
        """Without OSS VAT until 10,000 euros, counted from 1 January"""
        home = self.company_data["default_tax_sale"]
        self.sell(date(2026, 1, 5), "DE", (self.goods, 6000, home))
        self.sell(date(2026, 1, 6), "NL", (self.goods, 50000, home))
        self.sell(
            date(2026, 1, 7),
            "BE",
            (self.goods, 50000, None),
            partner=self.buyer("BE", vat="BE0477472701"),
        )
        advice = self.env["product.product"].create(
            {"name": "Advice", "type": "service"}
        )
        self.sell(date(2026, 1, 8), "DE", (advice, 50000, home))
        first = self.ret(Q1)
        self.assertEqual((first.threshold_year, first.threshold_last_year), (6000, 0))
        self.assertNotIn("have no OSS VAT", first.warnings or "")
        self.sell(date(2026, 4, 5), "BE", (self.service, 4000, home))
        over = self.sell(date(2026, 4, 6), "DE", (self.goods, 0.01, home))
        self.sell(date(2026, 4, 7), "DE", (self.goods, 100, self.oss("DE", 19)))
        ret = self.ret(Q2)
        self.assertEqual(ret.threshold_year, 10100.01)
        line = next(x for x in ret.warnings.split("\n") if "have no OSS VAT" in x)
        self.assertIn(f"{over.name} (", line)
        self.assertNotIn(",", line.split("OSS VAT: ")[1].split(" (")[0])

    def test_threshold_of_last_year(self):
        home = self.company_data["default_tax_sale"]
        self.sell(date(2025, 6, 5), "DE", (self.goods, 10000.01, home))
        sale = self.sell(date(2026, 1, 6), "DE", (self.goods, 1, home))
        ret = self.ret(Q1)
        self.assertEqual((ret.threshold_year, ret.threshold_last_year), (1, 10000.01))
        self.assertIn(sale.name, ret.warnings)

    def test_tax_without_a_country(self):
        de = self.oss("DE", 19)
        sale = self.sell(date(2026, 1, 5), "DE", (self.goods, 100, de))
        # Without the fiscal position the tax still knows its country
        de.fiscal_position_ids = False
        self.assertEqual(de.pan_oss_country_id.code, "DE")
        self.assertEqual(self.ret(Q1).amount_due, 19)
        de.pan_oss_country_id = False
        ret = self.env["pan.oss.return"].search([])
        ret.action_update()
        self.assertIn(de.name, ret.problems)
        self.assertTrue(sale)

    def test_other_warehouse(self):
        """Goods from a warehouse in Germany, and those that stay in that country"""
        if "stock.warehouse" not in self.env or not {"sale_line_ids", "move_ids"} & set(
            self.env["account.move.line"]._fields
        ):
            self.skipTest("Needs Sales and Inventory")
        self.env.user.group_ids |= self.env.ref("sales_team.group_sale_manager")
        self.env.user.group_ids |= self.env.ref("stock.group_stock_manager")
        address = self.buyer("DE", name="Lager Berlin")
        abroad = self.env["stock.warehouse"].create(
            {
                "name": "Berlin",
                "code": "BER",
                "partner_id": address.id,
                "company_id": self.company.id,
            }
        )
        self.goods.invoice_policy = "delivery"

        def order(code, rate, amount, warehouse=None):
            sale = self.env["sale.order"].create(
                {
                    "partner_id": self.buyer(code).id,
                    **({"warehouse_id": warehouse.id} if warehouse else {}),
                    "order_line": [
                        Command.create(
                            {
                                "product_id": self.goods.id,
                                "price_unit": amount,
                                "tax_ids": [Command.set(self.oss(code, rate).ids)],
                            }
                        )
                    ],
                }
            )
            sale.action_confirm()
            sale.picking_ids.move_ids.write({"quantity": 1, "picked": True})
            sale.picking_ids.button_validate()
            move = sale._create_invoices()
            move.write({"invoice_date": date(2026, 1, 5), "date": date(2026, 1, 5)})
            move.action_post()
            return move

        order("BE", 21, 100)
        order("BE", 21, 30, abroad)
        german = order("DE", 19, 10, abroad)
        ret = self.ret(Q1)
        self.assertEqual(
            self.lines(ret),
            [
                ("BE", "goods", "NL", "standard", 21, 100, 21),
                ("BE", "goods", "DE", "standard", 21, 30, 6.3),
                ("DE", "goods", "DE", "standard", 19, 10, 1.9),
            ],
        )
        self.assertEqual(ret.line_ids.mapped("dispatch_vat"), [False, "DE", "DE"])
        self.assertIn(f"do not belong on this return: {german.name}", ret.warnings)
        # Stock abroad is not in the threshold
        self.assertEqual(ret.threshold_year, 100)
        self.assertEqual([len(part[2]) for part in ret._pan_boxes()], [0, 1, 2])

    # --- Printed ------------------------------------------------------------------------

    def test_printed(self):
        de, be = self.oss("DE", 19), self.oss("BE", 21)
        sale = self.sell(date(2026, 1, 5), "DE", (self.goods, 1234.56, de))
        self.ret(Q1).action_file()
        self.credit(sale, date(2026, 4, 5), 100)
        self.sell(date(2026, 4, 6), "BE", (self.service, 50, be))
        self.sell(date(2026, 4, 6), "BE", (self.goods, 70, be))
        ret = self.ret(Q2)
        report = self.env["ir.actions.report"]
        html, _type = report._render_qweb_html(
            "pan_accounting_oss.report_pan_oss_return", ret.ids
        )
        for text in ("Q1.2026", "NL/000099998B57/Q2.2026", "Germany", "25.20"):
            self.assertIn(text, html.decode())
        name = "pan_accounting_oss.report_pan_oss_return_xlsx"
        data, _type = report._render_xlsx(name, ret.ids, {})
        rows = [
            [cell for cell in row if cell not in (None, "")]
            for row in load_workbook(io.BytesIO(data)).active.iter_rows(
                values_only=True
            )
        ]
        standard = ["Standard", "5", 21, "7"]
        for row in (
            ["2a", "Belgium", "BE", *standard, 50, "8", 10.5],
            ["2b", "Belgium", "BE", *standard, 70, "8", 14.7],
            ["3", "Germany", "DE", "Q1.2026", -19],
            ["4", "Belgium", "BE", 25.2],
            ["4", "Germany", "DE", -19],
            ["5", "To Pay", 25.2],
        ):
            self.assertIn(row, rows)

    # --- Together with the Dutch return ---------------------------------------------------

    def test_with_the_dutch_return_it_is_all_vat(self):
        """Nothing is on both returns and nothing is on neither"""
        if "l10n.nl.vat.statement" not in self.env:
            self.skipTest("Needs the Dutch VAT return")
        ref = self.env["account.chart.template"].with_company(self.company).ref
        de, home = self.oss("DE", 19), ref("btw_21")
        sale = self.sell(date(2026, 1, 5), "DE", (self.goods, 100.55, de))
        self.credit(sale, date(2026, 2, 5), 20)
        self.sell(date(2026, 1, 6), "NL", (self.goods, 1000.10, home))
        self.sell(
            date(2026, 1, 7),
            "NL",
            (self.goods, 10, home),
            (self.goods, 20, ref("btw_9")),
        )
        buy = self.env["account.move"].create(
            {
                "move_type": "in_invoice",
                "partner_id": self.buyer("NL").id,
                "invoice_date": date(2026, 1, 8),
                "date": date(2026, 1, 8),
                "invoice_line_ids": [
                    Command.create(
                        {
                            "name": "Desk",
                            "price_unit": 300,
                            "tax_ids": [Command.set(ref("btw_21_buy").ids)],
                        }
                    )
                ],
            }
        )
        buy.action_post()
        statement = self.env["l10n.nl.vat.statement"].create(
            {
                "from_date": Q1,
                "to_date": date(2026, 3, 31),
                "company_id": self.company.id,
            }
        )
        statement.statement_update()
        ret = self.ret(Q1)
        self.env.cr.execute(
            """SELECT -SUM(balance) FROM account_move_line
                WHERE company_id = %s AND parent_state = 'posted'
                  AND tax_line_id IS NOT NULL
                  AND date BETWEEN '2026-01-01' AND '2026-03-31'""",
            [self.company.id],
        )
        booked = float(self.env.cr.fetchone()[0])
        self.assertAlmostEqual(statement.btw_total + ret.amount_due, booked, 2)
        self.assertEqual(ret.amount_due, cents(Decimal("80.55") * Decimal("0.19")))
        # 3c, distance sales, is for who does not use the One Stop Shop
        lines = {line.code: line.omzet for line in statement.line_ids}
        self.assertEqual(lines["1a"], 1010.10)
        self.assertEqual(lines["3c"], 0)
        # Filed one after the other, in either order, both keep their amounts
        ret.action_file()
        statement.statement_update()
        self.assertAlmostEqual(statement.btw_total + ret.amount_due, booked, 2)

    def test_the_dutch_return_never_counts_oss(self):
        """Not in its own quarter, and not when it comes late"""
        if "l10n.nl.vat.statement" not in self.env:
            self.skipTest("Needs the Dutch VAT return")
        de = self.oss("DE", 19)
        home = (
            self.env["account.chart.template"].with_company(self.company).ref("btw_21")
        )
        self.sell(date(2026, 1, 5), "DE", (self.goods, 100, de))
        self.sell(date(2026, 1, 6), "NL", (self.goods, 100, home))
        first, second = self.env["l10n.nl.vat.statement"].create(
            [
                {"from_date": Q1, "to_date": date(2026, 3, 31)},
                {"from_date": Q2, "to_date": date(2026, 6, 30)},
            ]
        )
        first.statement_update()
        first.post()
        self.assertEqual(first.btw_total, 21)
        self.ret(Q1).action_file()
        late = self.sell(date(2026, 3, 5), "DE", (self.goods, 10, de))
        # Also when somebody follows the advice to take it along
        second.unreported_move_from_date = Q1
        second.statement_update()
        second.unreported_move_ids.l10n_nl_vat_statement_include = True
        second.statement_update()
        self.assertEqual(second.btw_total, 0)
        self.assertFalse(any(second.line_ids.mapped("omzet")))
        ret = self.ret(Q2)
        self.assertEqual(ret.correction_ids.move_ids, late)
        self.assertEqual(ret.amount_due, 1.9)
