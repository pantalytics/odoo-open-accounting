# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""The amounts against what a bookkeeper works out from the invoices, and against the
journal items by SQL."""

from datetime import date

from freezegun import freeze_time

from odoo import Command
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import Form, new_test_user, tagged

from odoo.addons.pan_l10n_nl_books.tests.common import DutchBooksCommon

JAN, MARCH, APRIL = date(2026, 1, 1), date(2026, 3, 31), date(2026, 4, 10)
START = date(2026, 4, 1)


@tagged("post_install", "post_install_l10n", "-at_install")
@freeze_time("2026-06-15")
class TestKor(DutchBooksCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.lamp, cls.advice = cls.env["product.product"].create(
            [
                {
                    "name": name,
                    "type": kind,
                    "lst_price": 100,
                    "taxes_id": [Command.set(cls.tax["btw_21"].ids)],
                    "supplier_taxes_id": [Command.set(cls.tax["btw_21_buy"].ids)],
                }
                for name, kind in (("Lamp", "consu"), ("Advice", "service"))
            ]
        )
        cls.customer_us = cls.env["res.partner"].create(
            {"name": "Smith Inc", "country_id": cls.env.ref("base.us").id}
        )

    def ref(self, xmlid, company=None):
        chart = self.env["account.chart.template"].with_company(company or self.company)
        return chart.ref(xmlid)

    def join(self, start=START, end=False):
        self.company.write({"pan_kor_start": start, "pan_kor_end": end})

    def make(self, kind, partner, product, amount, day=APRIL, post=True, **vals):
        """As a person does: the taxes come by themselves"""
        move = self.env["account.move"].create(
            {
                "move_type": kind,
                "partner_id": partner.id,
                "invoice_date": day,
                "date": day,
                "invoice_line_ids": [
                    Command.create({"product_id": product.id, "price_unit": amount})
                ],
                **vals,
            }
        )
        if post:
            move.action_post()
        return move

    def items(self, move):
        return sorted(
            (item.account_id.code, item.balance)
            for item in move.line_ids
            if item.balance
        )

    def balance(self, domain, params):
        self.env.flush_all()
        self.env.cr.execute(
            f"""SELECT COALESCE(SUM(l.balance), 0) FROM account_move_line l
                  JOIN account_account a ON a.id = l.account_id
                 WHERE l.company_id = %s AND l.parent_state = 'posted' AND {domain}""",
            [self.company.id, *params],
        )
        return float(self.env.cr.fetchone()[0])

    def statement(self, start=START, end=date(2026, 6, 30)):
        statement = self.env["l10n.nl.vat.statement"].create(
            {"from_date": start, "to_date": end}
        )
        statement.statement_update()
        return statement

    # --- Sales -------------------------------------------------------------------------

    def test_nothing_changes_without_a_date(self):
        before = self.make("out_invoice", self.customer_nl, self.lamp, 100)
        self.assertEqual(before.amount_tax, 21)
        self.join()
        self.assertEqual(before.amount_tax, 21)
        self.assertEqual(before.state, "posted")
        self.join(False)
        after = self.make("out_invoice", self.customer_nl, self.lamp, 100)
        self.assertEqual(after.amount_tax, 21)

    def test_sale_without_vat_from_the_first_day(self):
        self.join()
        old = self.make("out_invoice", self.customer_nl, self.lamp, 100, MARCH)
        new = self.make("out_invoice", self.customer_nl, self.lamp, 100, START)
        self.assertEqual((old.amount_total, new.amount_total), (121, 100))
        self.assertEqual(new.invoice_line_ids.tax_ids, self.ref("pan_kor_verkoop"))
        self.assertIn("artikel 25 Wet OB", new.taxes_legal_notes)
        self.assertEqual(sum(b for _code, b in self.items(new) if b > 0), 100)

    def test_which_sales(self):
        """Goods to other countries are in the scheme. A service there is taxed there."""
        self.join()
        kor, tax = self.ref("pan_kor_verkoop"), self.tax
        for partner, product, wanted in (
            (self.customer_nl, self.advice, kor),
            (self.customer_de, self.lamp, kor),
            (self.customer_us, self.lamp, kor),
            (self.customer_de, self.advice, tax["btw_X0_diensten"]),
            (self.customer_us, self.advice, self.ref("pan_btw_X1_d")),
        ):
            move = self.make("out_invoice", partner, product, 10)
            self.assertEqual(move.invoice_line_ids.tax_ids, wanted)

    def test_vat_by_hand_is_stopped(self):
        self.join()
        move = self.make("out_invoice", self.customer_nl, self.lamp, 100, post=False)
        self.assertFalse(move.pan_kor_message)
        move.invoice_line_ids.tax_ids = self.tax["btw_21"]
        self.assertIn("no VAT on an invoice", move.pan_kor_message)
        with self.assertRaisesRegex(UserError, "Update KOR Taxes"):
            move.action_post()
        move.action_pan_kor_taxes()
        self.assertFalse(move.pan_kor_message)
        move.action_post()
        self.assertEqual(move.amount_total, 100)

    def test_the_day_decides(self):
        """Another date on the form gives the taxes of that day"""
        self.join()
        with Form(
            self.env["account.move"].with_context(default_move_type="out_invoice")
        ) as form:
            form.partner_id = self.customer_nl
            with form.invoice_line_ids.new() as line:
                line.product_id = self.lamp
        self.assertEqual(form.record.amount_tax, 0)
        with form:
            form.invoice_date = MARCH
        self.assertEqual(form.record.amount_tax, 21)
        with form:
            form.invoice_date = APRIL
        self.assertEqual(form.record.amount_tax, 0)

    def test_credit_note_has_the_vat_of_its_invoice(self):
        old = self.make("out_invoice", self.customer_nl, self.lamp, 100, MARCH)
        self.join()
        note = old._reverse_moves([{"invoice_date": APRIL, "date": APRIL}])
        note.action_post()
        self.assertEqual((note.amount_tax, note.pan_kor_message), (21, False))
        self.assertFalse(self.company._pan_kor_wrong_entries())
        # And the other way around, after the scheme
        self.join(START, date(2026, 4, 30))
        free = self.make("out_invoice", self.customer_nl, self.lamp, 100)
        note = free._reverse_moves(
            [{"invoice_date": date(2026, 5, 5), "date": date(2026, 5, 5)}]
        )
        note.action_post()
        self.assertEqual(note.amount_tax, 0)

    # --- Purchases ----------------------------------------------------------------------

    def test_vat_on_a_bill_is_cost(self):
        self.join()
        bill = self.make("in_invoice", self.vendor_nl, self.lamp, 100.05)
        cost = bill.invoice_line_ids.account_id
        self.assertEqual(bill.amount_total, 121.06)
        self.assertEqual({code for code, b in self.items(bill) if b > 0}, {cost.code})
        self.assertEqual(self.balance("a.id = %s", [cost.id]), 121.06)
        part = bill._reverse_moves([{"invoice_date": APRIL, "date": APRIL}])
        part.invoice_line_ids.price_unit = 50
        part.action_post()
        self.assertEqual(self.balance("a.id = %s", [cost.id]), round(121.06 - 60.5, 2))

    def test_reverse_charged_is_still_paid(self):
        """4b, 4a and 2a are on the return, 5b is not, and the cost is with VAT"""
        self.join()
        transferred = self.ref("fiscal_position_template_transferred")
        self.make("in_invoice", self.vendor_de, self.lamp, 1000)
        self.make("in_invoice", self.vendor_de, self.advice, 100)
        self.make("in_invoice", self.customer_us, self.advice, 200)
        self.make(
            "in_invoice",
            self.vendor_nl,
            self.advice,
            300,
            fiscal_position_id=transferred.id,
        )
        statement = self.statement()
        lines = {line.code: (line.omzet, line.btw) for line in statement.line_ids}
        self.assertEqual(lines["4b"], (1100, 231))
        self.assertEqual(lines["4a"], (200, 42))
        self.assertEqual(lines["2a"], (300, 63))
        self.assertEqual(lines["5b"][1], 0)
        self.assertEqual(statement.btw_total, 336)
        bills = self.env["account.move"].search([("move_type", "=", "in_invoice")])
        cost = bills.invoice_line_ids.account_id
        self.assertEqual(self.balance("a.id = ANY(%s)", [cost.ids]), 1936)
        # What is on the accounts of the VAT is what is on the return
        vat = self.balance("l.tax_line_id IS NOT NULL AND a.id != ALL(%s)", [cost.ids])
        self.assertEqual(vat, -336)
        self.assertIn("incidentele btw-aangifte", " ".join(statement._pan_checks()))

    def test_a_bill_with_the_wrong_tax(self):
        """From an e-invoice, or typed: at posting the VAT goes to the cost"""
        self.join()
        bill = self.make("in_invoice", self.vendor_nl, self.lamp, 100, post=False)
        bill.invoice_line_ids.tax_ids = self.tax["btw_21_buy"]
        self.assertIn("not deducted", bill.pan_kor_message)
        bill.action_post()
        self.assertEqual(bill.invoice_line_ids.tax_ids, self.ref("pan_kor_ink_21"))
        self.assertEqual(bill.amount_total, 121)

    def test_customs(self):
        self.join()
        bill = self.make("in_invoice", self.vendor_nl, self.advice, 210, post=False)
        bill.invoice_line_ids.tax_ids = self.ref("pan_btw_douane")
        bill.action_post()
        self.assertEqual(bill.amount_total, 210)
        cost = bill.invoice_line_ids.account_id
        self.assertEqual(self.balance("a.id = %s", [cost.id]), 210)

    def test_an_asset_costs_its_vat(self):
        if "account.asset.profile" not in self.env:
            self.skipTest("Needs assets")
        Account = self.env["account.account"]
        asset, down, cost = Account.create(
            [
                {"name": "Van", "code": "019901", "account_type": "asset_fixed"},
                {
                    "name": "Written off",
                    "code": "019902",
                    "account_type": "asset_fixed",
                },
                {"name": "Depreciation", "code": "499901", "account_type": "expense"},
            ]
        )
        profile = self.env["account.asset.profile"].create(
            {
                "name": "Vans",
                "account_asset_id": asset.id,
                "account_depreciation_id": down.id,
                "account_expense_depreciation_id": cost.id,
                "journal_id": self.company_data["default_journal_misc"].id,
                "method_number": 5,
            }
        )
        self.join()
        bill = self.make("in_invoice", self.vendor_nl, self.lamp, 1000, post=False)
        bill.invoice_line_ids.write(
            {"account_id": asset.id, "asset_profile_id": profile.id}
        )
        bill.action_post()
        self.assertEqual(self.balance("a.id = %s", [asset.id]), 1210)
        self.assertEqual(bill.invoice_line_ids.asset_id.purchase_value, 1210)

    # --- The return --------------------------------------------------------------------

    def test_no_return_to_file(self):
        self.join()
        self.make("out_invoice", self.customer_nl, self.lamp, 100)
        self.make("in_invoice", self.vendor_nl, self.lamp, 50)
        statement = self.statement()
        self.assertEqual(statement.btw_total, 0)
        self.assertFalse(any(statement.line_ids.mapped("omzet")))
        self.assertEqual(
            statement._pan_checks(),
            ["Small businesses scheme (KOR): no VAT return to file."],
        )
        # A bill from before that comes in late has nothing for a return either
        later = self.statement(date(2026, 7, 1), date(2026, 9, 30))
        self.assertNotIn("before this period", " ".join(later._pan_checks()))
        before = self.statement(JAN, MARCH)
        self.assertNotIn("KOR", " ".join(before._pan_checks()))

    def test_entries_from_before_the_scheme_was_filled_in(self):
        """Nothing is changed on them, they are named"""
        old = self.make("out_invoice", self.customer_nl, self.lamp, 100)
        self.make("out_invoice", self.customer_nl, self.lamp, 100, MARCH)
        self.join()
        self.assertEqual(self.company._pan_kor_wrong_entries(), old)
        self.assertIn(old.name, " ".join(self.statement()._pan_checks()))
        self.assertIn(old.name, " ".join(self.company._pan_kor_messages()))

    # --- The turnover -------------------------------------------------------------------

    def test_turnover(self):
        self.make("out_invoice", self.customer_nl, self.lamp, 1000, JAN)
        self.join()
        self.make("out_invoice", self.customer_nl, self.lamp, 200)
        self.make("out_invoice", self.customer_de, self.lamp, 30)
        self.make("out_invoice", self.customer_de, self.advice, 7000)  # taxed there
        self.make("out_refund", self.customer_nl, self.lamp, 50)
        self.make("in_invoice", self.vendor_de, self.lamp, 7000)
        self.make("out_invoice", self.customer_nl, self.lamp, 7000, post=False)
        exempt = self.make("out_invoice", self.customer_nl, self.lamp, 7, post=False)
        exempt.invoice_line_ids.tax_ids = self.ref("pan_btw_vrijgesteld")
        exempt.action_post()
        van = self.make("out_invoice", self.customer_nl, self.lamp, 7000, post=False)
        van.invoice_line_ids.account_id = self.env["account.account"].create(
            {"name": "Van sold", "code": "019903", "account_type": "asset_fixed"}
        )
        van.action_post()
        overview = self.env["pan.kor.overview"].create({})
        self.assertEqual(overview.turnover, 1180)
        self.assertEqual((overview.left, overview.percentage), (18820, 5.9))
        items = self.env["account.move.line"].search(
            overview.action_view_items()["domain"]
        )
        self.assertEqual(-sum(items.mapped("balance")), 1180)
        # Rent of a building is exempt, and counts
        self.ref("pan_btw_vrijgesteld").pan_kor_turnover = True
        self.assertEqual(self.env["pan.kor.overview"].create({}).turnover, 1187)
        next_year = self.env["pan.kor.overview"].create({"year": 2027})
        self.assertEqual((next_year.turnover, next_year.last_turnover), (0, 1187))

    def test_sale_without_a_tax(self):
        """It would be counted by nobody, so the limit passes unseen"""
        self.join()
        move = self.make("out_invoice", self.customer_nl, self.lamp, 100, post=False)
        self.assertFalse(move.pan_kor_message)
        move.invoice_line_ids.tax_ids = False
        self.assertIn("a line without a tax", move.pan_kor_message)
        with self.assertRaisesRegex(UserError, "Update KOR Taxes"):
            move.action_post()
        move.action_pan_kor_taxes()
        self.assertEqual(move.invoice_line_ids.tax_ids, self.ref("pan_kor_verkoop"))
        move.action_post()
        self.assertEqual(self.company._pan_kor_turnover(*self.year()), 100)
        # A line without a product
        plain = self.make(
            "out_invoice",
            self.customer_nl,
            self.lamp,
            1,
            post=False,
            invoice_line_ids=[
                Command.create(
                    {"name": "Work", "price_unit": 40, "tax_ids": [Command.clear()]}
                )
            ],
        )
        self.assertIn("a line without a tax", plain.pan_kor_message)
        plain.action_pan_kor_taxes()
        plain.action_post()
        self.assertEqual(self.company._pan_kor_turnover(*self.year()), 140)

    def year(self):
        return JAN, date(2026, 12, 31)

    def test_what_may_be_without_a_tax(self):
        self.join()
        before = self.make("out_invoice", self.customer_nl, self.lamp, 1, MARCH, False)
        before.invoice_line_ids.tax_ids = False
        before.action_post()
        self.assertFalse(before.pan_kor_message)
        note = before._reverse_moves([{"invoice_date": APRIL, "date": APRIL}])
        note.action_post()
        accounts = self.env["account.account"].create(
            [
                {"name": "Passed on", "code": "149901", "account_type": kind}
                for kind in ("liability_current",)
            ]
            + [
                {"name": "Van", "code": "019903", "account_type": "asset_fixed"},
                {"name": "Profit", "code": "899903", "account_type": "income_other"},
            ]
        )
        for account in accounts:
            move = self.make("out_invoice", self.customer_nl, self.lamp, 10, post=False)
            move.invoice_line_ids.write({"tax_ids": False, "account_id": account.id})
            self.assertFalse(move.pan_kor_message, account.name)
            move.action_post()
        move = self.make("out_invoice", self.customer_nl, self.lamp, 10, post=False)
        move.invoice_line_ids = [
            Command.create({"display_type": "line_section", "name": "Section"}),
            Command.create({"display_type": "line_note", "name": "Note"}),
            Command.create({"name": "Free", "price_unit": 0, "tax_ids": []}),
        ]
        self.assertFalse(move.pan_kor_message)
        move.action_post()
        bill = self.make("in_invoice", self.vendor_nl, self.lamp, 10, post=False)
        bill.invoice_line_ids.tax_ids = False
        self.assertFalse(bill.pan_kor_message)
        bill.action_post()

    def test_overview_names_what_has_no_tax(self):
        """From before the check, and from the bank or the till"""
        self.join()
        self.assertFalse(self.env["pan.kor.overview"].create({}).untaxed)
        income = self.company_data["default_account_revenue"]
        cash = self.company_data["default_journal_cash"].default_account_id
        entry = self.env["account.move"].create(
            {
                "date": APRIL,
                "line_ids": [
                    Command.create({"account_id": income.id, "credit": 70}),
                    Command.create({"account_id": cash.id, "debit": 70}),
                ],
            }
        )
        entry.action_post()
        sale = self.make("out_invoice", self.customer_nl, self.lamp, 30)
        self.env.flush_all()
        self.env.cr.execute(
            "DELETE FROM account_move_line_account_tax_rel WHERE "
            "account_move_line_id = ANY(%s)",
            [sale.invoice_line_ids.ids],
        )
        self.env.cr.execute(
            "DELETE FROM account_account_tag_account_move_line_rel WHERE "
            "account_move_line_id = ANY(%s)",
            [sale.invoice_line_ids.ids],
        )
        self.env.invalidate_all()
        overview = self.env["pan.kor.overview"].create({})
        self.assertEqual((overview.turnover, overview.untaxed), (0, 100))
        self.assertIn(sale.name, overview.messages)
        self.assertIn(entry.name, overview.messages)
        items = self.env["account.move.line"].search(
            overview.action_view_untaxed()["domain"]
        )
        self.assertEqual(items.move_id, sale | entry)
        self.assertFalse(self.env["pan.kor.overview"].create({"year": 2027}).untaxed)

    def activities(self):
        return self.env["mail.activity"].search([("summary", "like", "KOR:")])

    def test_near_and_over_the_limit(self):
        """The example of the Belastingdienst: 19,750 and then 500"""
        accountant = self.env.ref("account.group_account_manager")
        self.env.user.group_ids |= accountant
        self.join(JAN)
        self.make("out_invoice", self.customer_nl, self.lamp, 15999.99)
        self.assertFalse(self.activities())
        self.make("out_invoice", self.customer_nl, self.lamp, 0.01)
        self.assertEqual(
            self.activities().summary, "KOR: turnover of 2026 near the limit"
        )
        self.make("out_invoice", self.customer_nl, self.lamp, 3750)
        self.assertEqual(len(self.activities()), 1)
        overview = self.env["pan.kor.overview"].create({})
        self.assertIn("250.00", overview.messages)
        day = date(2026, 6, 15)
        over = self.make(
            "out_invoice", self.customer_nl, self.lamp, 500, day, post=False
        )
        self.assertIn("20,250.00", over.pan_kor_message)
        with self.assertRaisesRegex(UserError, "06/14/2026 as KOR Last Day"):
            over.action_post()
        self.company.pan_kor_end = date(2026, 6, 14)
        with self.assertRaisesRegex(UserError, "does not apply"):
            over.action_post()
        over.action_pan_kor_taxes()
        over.action_post()
        self.assertEqual(over.amount_tax, 105)  # over the full amount
        self.assertIn("01/01/2028", " ".join(self.company._pan_kor_messages(day)))

    def test_together_over_the_limit(self):
        self.join(JAN)
        one = self.make("out_invoice", self.customer_nl, self.lamp, 12000, post=False)
        two = self.make("out_invoice", self.customer_nl, self.lamp, 8000.01, post=False)
        with self.assertRaisesRegex(UserError, "above"):
            (one | two).action_post()
        two.invoice_line_ids.price_unit = 8000
        (one | two).action_post()
        self.assertEqual(self.env["pan.kor.overview"].create({}).turnover, 20000)

    def test_over_by_an_entry(self):
        """The Point of Sale books entries: nothing stops those, so there is a to-do"""
        self.env.user.group_ids |= self.env.ref("account.group_account_manager")
        self.join(JAN)
        income = self.company_data["default_account_revenue"]
        cash = self.company_data["default_journal_cash"].default_account_id
        entry = self.env["account.move"].create(
            {
                "date": APRIL,
                "line_ids": [
                    Command.create(
                        {
                            "account_id": income.id,
                            "credit": 20001,
                            "tax_ids": [Command.set(self.ref("pan_kor_verkoop").ids)],
                        }
                    ),
                    Command.create({"account_id": cash.id, "debit": 20001}),
                ],
            }
        )
        entry.action_post()
        self.assertEqual(
            self.activities().summary, "KOR: turnover of 2026 above the limit"
        )
        self.assertIn("Leave the scheme at once", self.company._pan_kor_messages()[0])

    def test_too_much_last_year(self):
        self.make("out_invoice", self.customer_nl, self.lamp, 20001, date(2025, 6, 1))
        self.join()
        self.assertIn(
            "cannot start this year", " ".join(self.company._pan_kor_messages())
        )

    def test_draft_cancel_copy_and_fiscal_year(self):
        """Only what is posted counts, by calendar year whatever the fiscal year is"""
        self.company.write({"fiscalyear_last_month": "6", "fiscalyear_last_day": 30})
        old = self.make("out_invoice", self.customer_nl, self.lamp, 300, MARCH)
        self.join()
        year = (JAN, date(2026, 12, 31))
        sale = self.make("out_invoice", self.customer_nl, self.lamp, 100)
        self.assertEqual(self.company._pan_kor_turnover(*year), 400)
        sale.button_draft()
        self.assertEqual(self.company._pan_kor_turnover(*year), 300)
        sale.action_post()
        self.assertEqual(self.company._pan_kor_turnover(*year), 400)
        sale.button_draft()
        sale.button_cancel()
        self.assertEqual(self.company._pan_kor_turnover(*year), 300)
        self.assertEqual(self.env["pan.kor.overview"].create({}).turnover, 300)
        # A copy of an invoice with VAT
        again = old.copy({"invoice_date": APRIL})
        self.assertTrue(again.pan_kor_message)
        again.action_pan_kor_taxes()
        again.action_post()
        self.assertEqual(again.amount_total, 300)

    def test_other_currency(self):
        self.join(JAN)
        dollar = self.setup_other_currency("USD", rates=[("2026-01-01", 1.25)])
        sale = self.make(
            "out_invoice",
            self.customer_us,
            self.lamp,
            20000,
            currency_id=dollar.id,
        )
        self.assertEqual(sale.amount_total, 20000)
        self.assertEqual(self.env["pan.kor.overview"].create({}).turnover, 16000)
        bill = self.make(
            "in_invoice", self.vendor_nl, self.lamp, 100, currency_id=dollar.id
        )
        cost = bill.invoice_line_ids.account_id
        self.assertEqual(self.balance("a.id = %s", [cost.id]), 96.8)  # 121 / 1.25

    def test_lock_date(self):
        """The accounting date moves on, the day of the invoice decides"""
        self.join(JAN, date(2026, 4, 30))
        self.company.fiscalyear_lock_date = date(2026, 5, 31)
        sale = self.make("out_invoice", self.customer_nl, self.lamp, 100)
        self.assertGreater(sale.date, date(2026, 5, 31))
        self.assertEqual(sale.amount_tax, 0)
        self.assertEqual(self.env["pan.kor.overview"].create({}).turnover, 100)
        # Turning it off with closed books changes no entry
        self.join(False)
        self.assertEqual((sale.state, sale.amount_total), ("posted", 100))

    # --- Leaving --------------------------------------------------------------------------

    def test_leaving(self):
        self.join(START, date(2026, 5, 31))
        inside = self.make(
            "out_invoice", self.customer_nl, self.lamp, 100, date(2026, 5, 31)
        )
        outside = self.make(
            "out_invoice", self.customer_nl, self.lamp, 100, date(2026, 6, 1)
        )
        bill = self.make("in_invoice", self.vendor_nl, self.lamp, 100, date(2026, 6, 1))
        self.assertEqual(
            (inside.amount_tax, outside.amount_tax, bill.amount_tax), (0, 21, 21)
        )
        self.assertEqual(bill.invoice_line_ids.tax_ids, self.tax["btw_21_buy"])
        # A draft that waited
        late = self.make("out_invoice", self.customer_nl, self.lamp, 100, post=False)
        late.invoice_date = date(2026, 6, 2)
        self.assertIn("does not apply", late.pan_kor_message)
        late.action_pan_kor_taxes()
        self.assertEqual(late.amount_tax, 21)
        # Without a product: the tax that the scheme replaced
        loose = self.make("in_invoice", self.vendor_nl, self.lamp, 100, post=False)
        loose.invoice_line_ids.product_id = False
        loose.invoice_line_ids.tax_ids = self.ref("pan_kor_ink_9")
        loose.invoice_date = loose.date = date(2026, 6, 2)
        loose.action_post()
        self.assertEqual(loose.invoice_line_ids.tax_ids.amount, 9)
        self.assertNotIn(loose.invoice_line_ids.tax_ids, self.ref("pan_kor").tax_ids)

    def test_dates(self):
        with self.assertRaises(ValidationError):
            self.join(START, MARCH)
        with self.assertRaises(ValidationError):
            self.join(False, MARCH)

    # --- Orders, companies, roles --------------------------------------------------------

    def test_orders(self):
        if "sale.order" not in self.env:
            self.skipTest("Needs Sales")
        self.env.user.group_ids |= self.env.ref("sales_team.group_sale_manager")
        self.join()

        def order(day):
            return self.env["sale.order"].create(
                {
                    "partner_id": self.customer_nl.id,
                    "date_order": day,
                    "order_line": [Command.create({"product_id": self.advice.id})],
                }
            )

        self.assertEqual(order(date(2026, 3, 15)).amount_tax, 21)
        self.assertEqual(order(date(2026, 4, 15)).amount_tax, 0)
        # Ordered before, invoiced after: somebody has to decide about the price
        old = order(date(2026, 3, 15))
        old.action_confirm()
        old.order_line.qty_delivered = 1
        invoice = old._create_invoices()
        with self.assertRaisesRegex(UserError, "Update KOR Taxes"):
            invoice.action_post()
        invoice.action_pan_kor_taxes()
        invoice.action_post()
        self.assertEqual(invoice.amount_total, 100)

    def test_branch(self):
        """For the whole business: the dates and the turnover of the main company"""
        self.company.child_ids = [Command.create({"name": "Shop B"})]
        self.cr.precommit.run()
        shop = self.company.child_ids
        self.env.user.company_ids |= shop
        self.join()
        sale = self.make("out_invoice", self.customer_nl, self.lamp, 100)
        other = self.make(
            "out_invoice", self.customer_nl, self.lamp, 40, company_id=shop.id
        )
        self.assertEqual((sale.amount_tax, other.amount_tax), (0, 0))
        overview = self.env["pan.kor.overview"].with_company(shop).create({})
        self.assertEqual((overview.company_id, overview.turnover), (self.company, 140))

    def test_another_company_notices_nothing(self):
        other = self.setup_other_company(name="Other BV")["company"]
        self.join()
        self.assertFalse(other._pan_kor_on(APRIL))
        self.assertFalse(other._pan_kor_turnover(JAN, date(2026, 12, 31)))

    def test_roles(self):
        self.join()

        def user(login, group):
            return new_test_user(
                self.env,
                login,
                f"base.group_user,account.{group}",
                company_id=self.company.id,
                company_ids=[Command.set(self.company.ids)],
            )

        seller = user("kor_seller", "group_account_invoice")
        reader = user("kor_reader", "group_account_readonly")
        move = self.make("out_invoice", self.customer_nl, self.lamp, 17000, post=False)
        move.with_user(seller).action_post()
        self.assertEqual(move.with_user(seller).amount_tax, 0)
        self.assertEqual(
            self.env["pan.kor.overview"].with_user(reader).create({}).turnover, 17000
        )
        # The rights of this module alone: the group must not come from another one
        boss = user("kor_boss", "group_account_manager")
        rules = self.env["ir.model.access"].search(
            [("model_id.model", "=", "pan.kor.overview")]
        )
        self.assertIn(self.env.ref("account.group_account_manager"), rules.group_id)
        self.assertEqual(
            self.env["pan.kor.overview"].with_user(boss).create({}).turnover, 17000
        )
        with self.assertRaises(AccessError):
            self.env["pan.kor.overview"].with_user(seller).create({})
        menu = self.env.ref("pan_l10n_nl_kor.menu_kor_overview")
        abroad = self.env["res.company"].create(
            {"name": "Abroad", "country_id": self.env.ref("base.us").id}
        )
        reader.sudo().company_ids |= abroad
        for company, shown in ((self.company, True), (abroad, False)):
            env = self.env(user=reader, context={"allowed_company_ids": company.ids})
            menus = env["ir.ui.menu"].load_web_menus(False)
            self.assertEqual(menu.id in menus, shown, company.name)
        with self.assertRaises(AccessError):
            self.company.with_user(seller).pan_kor_start = False

    def test_turnover_of_another_company(self):
        self.join()
        self.make("out_invoice", self.customer_nl, self.lamp, 17000)
        other = self.setup_other_company(name="Other BV")["company"]
        stranger = new_test_user(
            self.env,
            "kor_stranger",
            "account.group_account_manager",
            company_id=other.id,
            company_ids=[Command.set(other.ids)],
        )
        Overview = self.env["pan.kor.overview"].with_user(stranger)
        vals = {"company_id": self.company.id}
        with self.assertRaises(AccessError):
            Overview.create(vals).read(["turnover"])
        with self.assertRaises(AccessError):
            Overview.onchange({**vals, "year": 2025}, ["year"], {"turnover": {}})
        with self.assertRaises(AccessError):
            Overview.new(vals).action_view_items()

    # --- The taxes themselves ------------------------------------------------------------

    def test_every_tax_has_its_counterpart(self):
        """Dutch VAT that is charged or deducted has a tax in the scheme, with the same
        rate, and one that deducts nothing"""
        schemes = self.ref("pan_kor").tax_ids
        self.assertEqual(len(schemes), 10)
        taxes = self.env["account.tax"].search([("company_id", "=", self.company.id)])
        for tax in taxes.filtered(lambda t: t.country_code == "NL") - schemes:
            found = self.ref("pan_kor").map_tax(tax)
            if tax._pan_kor_is_vat():
                self.assertNotEqual(found, tax, tax.name)
                self.assertFalse(found._pan_kor_is_vat(), tax.name)
                if tax.type_tax_use == "purchase":
                    self.assertEqual(found.amount, tax.amount)

    def test_a_company_that_had_the_chart_already(self):
        """As the install does it: the same taxes as a new company, and nothing twice"""
        chart = self.env["account.chart.template"]
        position = self.ref("pan_kor")

        def taxes():
            # The accounting tests of Odoo add copies of taxes, which have no external id
            return {
                tax.name: (
                    tax.amount,
                    {t.id for t in tax.original_tax_ids if t.get_external_id()[t.id]},
                    len(tax.repartition_line_ids),
                )
                for tax in self.ref("pan_kor").tax_ids
            }

        wanted = taxes()
        position.tax_ids.unlink()
        position.unlink()
        chart._pan_kor_add_taxes(self.company)
        chart._pan_kor_add_taxes(self.company)
        self.assertEqual(taxes(), wanted)
        self.join()
        move = self.make("out_invoice", self.customer_nl, self.lamp, 100)
        self.assertEqual(move.amount_tax, 0)
