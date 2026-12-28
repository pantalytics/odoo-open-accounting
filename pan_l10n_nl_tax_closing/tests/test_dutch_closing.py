# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""Four returns, their entries, and the books after them, by SQL."""

import math
from datetime import date, timedelta
from random import Random

from freezegun import freeze_time

from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import new_test_user, tagged

from odoo.addons.pan_l10n_nl_books.tests.common import DutchBooksCommon

QUARTERS = [
    (date(2026, 1, 1), date(2026, 3, 31)),
    (date(2026, 4, 1), date(2026, 6, 30)),
    (date(2026, 7, 1), date(2026, 9, 30)),
    (date(2026, 10, 1), date(2026, 12, 31)),
]


@tagged("post_install", "-at_install")
@freeze_time("2027-01-10")
class TestDutchClosing(DutchBooksCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.chart = cls.env["account.chart.template"].with_company(cls.company)
        cls.debt = cls.chart.ref("vat_tax_liabilities")

    def make_return(self, period=QUARTERS[0]):
        statement = self.env["l10n.nl.vat.statement"].create(
            {"from_date": period[0], "to_date": period[1]}
        )
        statement.statement_update()
        return statement

    def sql(self, query, *params):
        self.env.flush_all()
        self.env.cr.execute(query, params)
        return self.env.cr.fetchall()

    def vat_left(self, last="2099-01-01"):
        """{account: balance} of every account that has an item with a VAT grid"""
        return {
            code: balance
            for code, balance in self.sql(
                """SELECT account_id, ROUND(SUM(balance), 2) FROM account_move_line
                    WHERE parent_state = 'posted' AND company_id = %s AND date <= %s
                      AND account_id IN (
                        SELECT ml.account_id FROM account_move_line ml
                          JOIN account_account_tag_account_move_line_rel r
                               ON r.account_move_line_id = ml.id
                          JOIN account_account_tag t ON t.id = r.account_account_tag_id
                         WHERE t.name->>'en_US' ILIKE '%%(btw)%%')
                 GROUP BY account_id HAVING ROUND(SUM(balance), 2) <> 0""",
                self.company.id,
                last,
            )
        }

    def on(self, account, move=None):
        return float(
            self.sql(
                """SELECT COALESCE(SUM(balance), 0) FROM account_move_line
                    WHERE parent_state = 'posted' AND account_id = %s
                      AND (%s IS NULL OR move_id = %s)""",
                account.id,
                move,
                move,
            )[0][0]
        )

    def filed_by_sql(self, first, last):
        """5c in whole euros: every box rounded in favour of the company"""
        rows = self.sql(
            """SELECT SUBSTRING(t.name->>'en_US' FROM '[0-9][a-z]'), SUM(ml.balance)
                 FROM account_move_line ml
                 JOIN account_move m ON m.id = ml.move_id
                 JOIN account_account_tag_account_move_line_rel r
                      ON r.account_move_line_id = ml.id
                 JOIN account_account_tag t ON t.id = r.account_account_tag_id
                WHERE ml.parent_state = 'posted' AND t.name->>'en_US' ILIKE '%%(btw)%%'
                  AND ml.company_id = %s
                  AND COALESCE(m.invoice_date, ml.date) BETWEEN %s AND %s
             GROUP BY 1""",
            self.company.id,
            first,
            last,
        )
        total = 0
        for code, balance in rows:
            cents = round(float(balance) * 100)
            if code == "5b":
                total -= math.ceil(cents / 100)
            else:
                total += math.floor(-cents / 100)
        return total

    def test_a_year(self):
        random = Random(3)
        tax = self.tax | {
            key: self.chart.ref(key) for key in ("pan_btw_ink_9", "btw_E2", "btw_9_buy")
        }
        choices = [
            ("out_invoice", self.customer_nl, "btw_21"),
            ("out_invoice", self.customer_nl, "btw_9"),
            ("out_refund", self.customer_nl, "btw_21"),
            ("out_invoice", self.customer_de, "btw_X0_producten"),
            ("in_invoice", self.vendor_nl, "btw_21_buy"),
            ("in_invoice", self.vendor_nl, "btw_9_buy"),
            ("in_refund", self.vendor_nl, "btw_21_buy"),
            ("in_invoice", self.vendor_nl, "pan_btw_ink_9"),
            ("in_invoice", self.vendor_de, "btw_I_21"),
            ("in_invoice", self.vendor_de, "btw_E2"),
        ]
        for first, last in QUARTERS:
            for _number in range(15):
                kind, partner, key = random.choice(choices)
                day = first + timedelta(days=random.randrange((last - first).days + 1))
                self._book(
                    kind, partner, random.randrange(1000, 999999) / 100, tax[key], day
                )
        self._book(
            "in_invoice", self.vendor_nl, 77777.77, tax["btw_21_buy"], date(2026, 8, 2)
        )
        filed = []
        for first, last in QUARTERS:
            filed.append(self.filed_by_sql(first, last))
            statement = self.make_return((first, last))
            statement.post()
            entry = statement.pan_closing_ids.move_ids
            self.assertEqual(statement.pan_filing_total, filed[-1])
            self.assertEqual(self.on(self.debt, entry.id), -filed[-1])
            self.assertLess(abs(filed[-1] - statement.btw_total), 8)
            self.assertFalse(self.vat_left(last))
            self.assertEqual(self.company.tax_lock_date, last)
        self.assertTrue(min(filed) < 0 < max(filed))
        self.assertEqual(self.on(self.debt), -sum(filed))
        # What is rounded away is income, in the account of the Dutch chart
        self.assertLess(self.on(self.chart.ref("4950")), 0)

    def test_the_entry(self):
        self._book_quarter()
        statement = self._statement()
        statement.post()
        # 21% of 1000.10 and 9% of 200, less 21% of 100 and of 400.55; 4b and 5b equal
        self.assertEqual(statement.pan_filing_total, 210 - 21 + 18 - 85 + 0)
        closing = statement.pan_closing_ids
        self.assertEqual(closing.date_due, date(2026, 4, 30))
        self.assertEqual(statement.pan_closing_due, statement.pan_filing_total)
        self.assertEqual(statement.pan_view_closing()["res_id"], closing.move_ids.id)
        # The entry is on no return
        self.assertFalse(closing.move_ids.l10n_nl_vat_statement_id)
        self.assertEqual(self.vat_left("2026-03-31"), {})

    def test_reset_and_post_again(self):
        self._book_quarter()
        statement = self._statement()
        statement.post()
        first, before = statement.pan_closing_ids.move_ids, statement.pan_filing_total
        statement.reset()
        self.assertEqual(first.state, "cancel")
        self.assertEqual(self.on(self.debt), 0)
        self.assertFalse(statement.pan_closing_posted)
        self.assertEqual(self.company.tax_lock_date, date(2026, 3, 31))
        with self.assertRaises(UserError):
            statement.pan_create_closing()
        self.company.tax_lock_date = False
        self._book("out_invoice", self.customer_nl, 100, self.tax["btw_21"])
        statement.statement_update()
        statement.post()
        self.assertEqual(statement.pan_filing_total, before + 21)
        self.assertEqual(self.on(self.debt), -before - 21)
        self.assertEqual(self.vat_left("2026-03-31"), {})
        statement.reset()
        statement.unlink()
        self.assertFalse(self.env["pan.tax.closing"].search([]))

    def test_late_bill(self):
        """Dated in the first quarter, booked in the second: added to that return"""
        self._book_quarter()
        statement = self._statement()
        statement.post()
        late = self._book("in_invoice", self.vendor_nl, 1000, self.tax["btw_21_buy"])
        self.assertGreater(late.date, date(2026, 3, 31))
        second = self.make_return(QUARTERS[1])
        second.add_all_undeclared_invoices()
        second.statement_update()
        second.post()
        self.assertEqual(second.pan_filing_total, 209 - 210)
        self.assertFalse(self.vat_left())

    def test_correction_by_hand(self):
        """Private use at 1d, with a grid and without a tax"""
        self._book_quarter()
        tag = self.env["account.account.tag"].search(
            [("name", "=", "1d (BTW)"), ("country_id.code", "=", "NL")]
        )
        private = self.chart.ref("1503")
        self.env["account.move"].create(
            {
                "date": date(2026, 3, 31),
                "line_ids": [
                    Command.create(
                        {
                            "account_id": private.id,
                            "balance": -50.4,
                            "tax_tag_ids": [Command.set(tag.ids)],
                        }
                    ),
                    Command.create(
                        {"account_id": self.chart.ref("4960").id, "balance": 50.4}
                    ),
                ],
            }
        ).action_post()
        statement = self._statement()
        self.assertIn("Add this yourself", statement.pan_check_messages)
        statement.post()
        self.assertEqual(statement.pan_closing_due, statement.pan_filing_total + 50)
        self.assertEqual(self.on(private), 0)

    def test_books_and_return_differ(self):
        """5d filled in by hand: no entry, and a reason"""
        self._book_quarter()
        statement = self._statement()
        statement.line_ids.filtered(lambda ln: ln.code == "5d").btw = -20
        self.assertIn("no closing entry", statement.pan_check_messages)
        statement.post()
        self.assertFalse(statement.pan_closing_ids)
        self.assertFalse(self.company.tax_lock_date)
        with self.assertRaisesRegex(UserError, "The VAT accounts say"):
            statement.pan_create_closing()
        statement.reset()
        self.assertEqual(statement.state, "draft")

    def test_closed_by_hand(self):
        """The VAT is moved once, whichever of the two is first"""
        Closing = self.env["pan.tax.closing"]
        self._book_quarter()
        closing = Closing._pan_close(self.company, *QUARTERS[0])
        owed = closing.amount_total
        statement = self._statement()
        self.assertIn("There is a closing already", statement.pan_check_messages)
        statement.post()
        self.assertFalse(statement.pan_closing_ids)
        self.assertEqual(self.on(self.debt), -owed)
        statement.reset()
        closing.action_draft()
        closing.unlink()
        statement.post()
        self.assertEqual(self.on(self.debt), -statement.pan_filing_total)
        # And after the return there is only the next quarter to close
        closing = Closing._pan_close(self.company, *QUARTERS[1])
        self.assertEqual(closing.amount_total, 209.79)

    def test_posted_before_this_module(self):
        """Nothing happens to it until somebody presses the button"""
        self._book_quarter()
        statement = self._statement()
        statement.write({"state": "posted"})
        moves = statement._compute_move_lines().move_id
        moves.write({"l10n_nl_vat_statement_id": statement.id})
        self.assertFalse(statement.pan_closing_posted)
        statement.finalize()
        statement.pan_create_closing()
        self.assertEqual(self.on(self.debt), -statement.pan_filing_total)
        # Twice is once
        statement.pan_create_closing()
        self.assertEqual(len(statement.pan_closing_ids.move_ids), 1)

    def test_paid(self):
        self._book_quarter()
        statement = self._statement()
        statement.post()
        due = statement.pan_closing_ids.move_ids.line_ids.filtered("date_maturity")
        bank = self.company_data["default_journal_bank"].default_account_id
        payment = self.env["account.move"].create(
            {
                "date": date(2026, 4, 28),
                "line_ids": [
                    Command.create(
                        {"account_id": self.debt.id, "balance": -due.balance}
                    ),
                    Command.create({"account_id": bank.id, "balance": due.balance}),
                ],
            }
        )
        payment.action_post()
        (due | payment.line_ids.filtered(lambda ln: ln.balance > 0)).reconcile()
        self.assertEqual(statement.pan_closing_due, 0)
        with self.assertRaisesRegex(UserError, "matched"):
            statement.reset()
        self.assertEqual(statement.state, "posted")

    def test_bookkeeper(self):
        self._book_quarter()
        user = new_test_user(self.env, "boekhouder", "account.group_account_user")
        statement = self._statement().with_user(user)
        statement.post()
        self.assertTrue(statement.pan_closing_posted)
        statement.reset()

    def test_year_return(self):
        self._book_quarter()
        statement = self.make_return((date(2026, 1, 1), date(2026, 12, 31)))
        statement.post()
        self.assertEqual(statement.pan_closing_ids.date_due, date(2027, 3, 31))

    def test_small_businesses_scheme(self):
        """Only what is reverse-charged is to be paid, and nothing is deducted"""
        if "pan_kor_start" not in self.company:
            self.skipTest("Needs pan_l10n_nl_kor")
        self.company.pan_kor_start = date(2026, 1, 1)
        product, service = self.env["product.product"].create(
            [
                {
                    "name": kind,
                    "type": kind,
                    "taxes_id": [Command.set(self.tax["btw_21"].ids)],
                    "supplier_taxes_id": [Command.set(self.tax["btw_21_buy"].ids)],
                }
                for kind in ("consu", "service")
            ]
        )
        us = self.env["res.partner"].create(
            {"name": "Smith Inc", "country_id": self.env.ref("base.us").id}
        )
        transferred = self.chart.ref("fiscal_position_template_transferred")
        for kind, partner, what, amount, vals in (
            ("out_invoice", self.customer_nl, product, 1000, {}),
            ("in_invoice", self.vendor_nl, product, 100, {}),
            ("in_invoice", self.vendor_de, product, 1000.30, {}),
            ("in_invoice", us, service, 200, {}),
            (
                "in_invoice",
                self.vendor_nl,
                service,
                300,
                {"fiscal_position_id": transferred.id},
            ),
        ):
            self.env["account.move"].create(
                {
                    "move_type": kind,
                    "partner_id": partner.id,
                    "invoice_date": date(2026, 2, 1),
                    "date": date(2026, 2, 1),
                    "invoice_line_ids": [
                        Command.create({"product_id": what.id, "price_unit": amount})
                    ],
                    **vals,
                }
            ).action_post()
        statement = self.make_return()
        self.assertNotIn("no closing entry", statement.pan_check_messages)
        statement.post()
        boxes = {ln.code: ln.btw for ln in statement.line_ids if ln.btw}
        self.assertEqual(
            boxes, {"4b": 210.06, "4a": 42, "2a": 63, "5a": 315.06, "5c": 315.06}
        )
        # 4b 210.06, 4a 42.00, 2a 63.00, each in whole euros
        self.assertEqual(statement.pan_closing_due, 210 + 42 + 63)
        self.assertEqual(self.on(self.debt), -315)
        self.assertFalse(self.vat_left())

    def test_with_the_one_stop_shop(self):
        """Two returns, two debts, in either order, also on the same account"""
        if "pan.oss.return" not in self.env:
            self.skipTest("Needs pan_accounting_oss")
        self.company._map_eu_taxes()
        german = self.env["account.tax"].search(
            [
                ("company_id", "=", self.company.id),
                ("pan_oss_country_id", "=", self.env.ref("base.de").id),
                ("amount", "=", 19),
            ],
            limit=1,
        )
        home = self.tax["btw_21"].repartition_line_ids.account_id
        accounts = german.repartition_line_ids.account_id
        for first, last in QUARTERS[:2]:
            day = first + timedelta(days=9)
            self._book("out_invoice", self.customer_nl, 100, self.tax["btw_21"], day)
            self.customer_de.vat = False
            self._book("out_invoice", self.customer_de, 200, german, day)
            oss = self.env["pan.oss.return"].create(
                {"year": first.year, "quarter": str((first.month + 2) // 3)}
            )
            oss.action_update()
            if first == QUARTERS[0][0]:
                oss.action_file()
            statement = self.make_return((first, last))
            statement.post()
            if first != QUARTERS[0][0]:
                oss.action_file()
            self.assertEqual(statement.pan_closing_due, 21)
            self.assertEqual(oss.amount_due, 38)
            for account in home | accounts:
                self.assertEqual(self.on(account), 0, account.code)
            due = statement.pan_closing_ids.move_ids.line_ids
            self.assertFalse(due & oss.move_id.line_ids)
        # The German VAT is on the account of the Dutch, as some set it up
        german.repartition_line_ids.filtered("account_id").account_id = home[:1]
        first, last = QUARTERS[2]
        self._book("out_invoice", self.customer_nl, 100, self.tax["btw_21"], first)
        self._book("out_invoice", self.customer_de, 200, german, first)
        statement = self.make_return((first, last))
        statement.post()
        self.assertEqual(statement.pan_closing_due, 21)
        self.assertEqual(self.on(home[:1]), -38)

    def test_a_branch(self):
        """On the return and in the entry of the company, and once"""
        branch = self.env["res.company"].create(
            {"name": "Branch", "parent_id": self.company.id}
        )
        self.env.user.company_ids += branch
        self.cr.precommit.run()

        def sell(amount):
            move = self._book(
                "out_invoice", self.customer_nl, 1, self.tax["btw_21"]
            ).copy({"company_id": branch.id, "invoice_date": date(2026, 2, 10)})
            move.invoice_line_ids.price_unit = amount
            move.action_post()
            self.assertEqual(move.company_id, branch)

        sell(5000)
        statement = self.make_return()
        statement.post()
        # 21% of 1 and of 5000, down
        self.assertEqual(statement.pan_filing_total, 1050)
        self.assertEqual(self.on(self.debt), -1050)
        left = """SELECT COALESCE(SUM(balance), 0) FROM account_move_line
                   WHERE parent_state = 'posted' AND account_id = %s"""
        vat = self.tax["btw_21"].repartition_line_ids.account_id
        self.assertEqual(self.sql(left, vat.id), [(0,)])
        entry = statement.pan_closing_ids.move_ids
        with self.assertRaisesRegex(UserError, "Reset that"):
            entry._reverse_moves([{"date": date(2026, 4, 1)}], cancel=True)
        # The year is locked: the reset reverses the entry
        self.company.fiscalyear_lock_date = date(2026, 12, 31)
        statement.reset()
        self.assertEqual(entry.state, "posted")
        self.assertEqual(self.on(self.debt), 0)
        statement.statement_update()
        statement.post()
        self.assertEqual(self.on(self.debt), -1050)
        self.assertEqual(self.sql(left, vat.id), [(0,)])

    def test_period_that_is_not_over(self):
        statement = self.make_return((date(2027, 1, 1), date(2027, 1, 31)))
        with self.assertRaisesRegex(UserError, "can be closed after"):
            statement.post()
        self.assertEqual(statement.state, "draft")
        self.assertFalse(self.company.tax_lock_date)

    def test_state_not_by_hand(self):
        self._book_quarter()
        statement = self._statement()
        statement.post()
        user = new_test_user(
            self.env,
            "nl_by_hand",
            "account.group_account_user",
            company_id=self.company.id,
            company_ids=[Command.set(self.company.ids)],
        )
        own = statement.with_user(user)
        with self.assertRaisesRegex(UserError, "with the buttons only"):
            own.state = "draft"
        with self.assertRaisesRegex(UserError, "with the buttons only"):
            own.pan_closing_ids.pan_nl_statement_id = False
        with self.assertRaisesRegex(UserError, "with the buttons only"):
            self.env["pan.tax.closing"].with_user(user).create(
                {
                    "date_from": date(2027, 1, 1),
                    "date_to": date(2027, 1, 31),
                    "pan_nl_statement_id": statement.id,
                }
            )
        own.reset()
        self.assertEqual(statement.state, "draft")
        self.assertFalse(statement.pan_closing_posted)
