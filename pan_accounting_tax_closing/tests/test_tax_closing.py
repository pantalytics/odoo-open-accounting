# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""Every amount against SQL on the journal items, not against the module's own sums."""

from datetime import date, timedelta
from random import Random

from freezegun import freeze_time

from odoo import Command
from odoo.exceptions import AccessError, RedirectWarning, UserError
from odoo.tests import Form, new_test_user, tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

QUARTERS = [
    (date(2025, 7, 1), date(2025, 9, 30)),
    (date(2025, 10, 1), date(2025, 12, 31)),
    (date(2026, 1, 1), date(2026, 3, 31)),
    (date(2026, 4, 1), date(2026, 6, 30)),
]
Q1, Q2 = QUARTERS[:2]


@tagged("post_install", "-at_install")
@freeze_time("2026-07-10")
class TestTaxClosing(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        cls.sale = cls.company_data["default_tax_sale"]
        cls.purchase = cls.company_data["default_tax_purchase"]
        cls.Closing = cls.env["pan.tax.closing"]
        cls.office = cls.env["res.partner"].create({"name": "Tax Office"})
        cls.company.pan_tax_office_id = cls.office
        cls.rounding = cls.make_account("Rounding", "659990", "expense")
        cls.company.pan_tax_rounding_account_id = cls.rounding
        cls.group = cls.sale.tax_group_id

    @classmethod
    def make_account(cls, name, code, kind, company=None, **vals):
        return (
            cls.env["account.account"]
            .with_company(company or cls.company)
            .create({"name": name, "code": code, "account_type": kind, **vals})
        )

    def book(self, kind, day, amount, tax=None, company=None, currency=None):
        data = company or self.company_data
        tax = (
            tax
            or data[
                "default_tax_sale" if kind.startswith("out") else "default_tax_purchase"
            ]
        )
        move = (
            self.env["account.move"]
            .with_company(data["company"])
            .create(
                {
                    "move_type": kind,
                    "partner_id": self.partner_a.id,
                    "invoice_date": day,
                    "date": day,
                    "currency_id": (currency or data["currency"]).id,
                    "invoice_line_ids": [
                        Command.create(
                            {
                                "name": "x",
                                "price_unit": amount,
                                "tax_ids": [Command.set(tax.ids)],
                            }
                        )
                    ],
                }
            )
        )
        move.action_post()
        return move

    def sql(self, query, *params):
        self.env.flush_all()
        self.env.cr.execute(query, params)
        return [round(float(row[0]), 2) for row in self.env.cr.fetchall()]

    def on_accounts(self, accounts, last="2099-01-01", company=None):
        """The balance of accounts, all posted items"""
        return self.sql(
            """SELECT COALESCE(SUM(balance), 0) FROM account_move_line
                WHERE parent_state = 'posted' AND account_id IN %s AND date <= %s
                  AND company_id IN %s""",
            tuple(accounts.ids),
            last,
            tuple((company or self.company).ids),
        )[0]

    def tax_booked(self, first, last, company=None):
        """What is owed: the tax items dated in the period, turned around"""
        return -self.sql(
            """SELECT COALESCE(SUM(balance), 0) FROM account_move_line
                WHERE parent_state = 'posted' AND tax_line_id IS NOT NULL
                  AND date BETWEEN %s AND %s AND company_id IN %s""",
            first,
            last,
            tuple((company or self.company).ids),
        )[0]

    @property
    def vat_accounts(self):
        taxes = self.sale | self.purchase
        return taxes.repartition_line_ids.account_id

    @property
    def due_accounts(self):
        return self.group.tax_payable_account_id | self.group.tax_receivable_account_id

    def close(self, period=Q1, companies=None, **kwargs):
        return self.Closing._pan_close(companies or self.company, *period, **kwargs)

    # --- Amounts ---------------------------------------------------------------------

    def test_a_year_from_july(self):
        """Random sales and bills in two currencies, credit notes, four quarters"""
        random = Random(7)
        self.company.write({"fiscalyear_last_month": "6", "fiscalyear_last_day": 30})
        other = self.setup_other_currency("EUR")
        for first, last in QUARTERS:
            for _number in range(12):
                day = first + timedelta(days=random.randrange((last - first).days + 1))
                kind = random.choice(
                    ["out_invoice", "out_invoice", "out_refund", "in_invoice"]
                )
                amount = random.randrange(100, 99999) / 100
                self.book(
                    kind, day, amount, currency=random.choice([None, None, other])
                )
        # A quarter to reclaim
        self.book("in_invoice", date(2026, 5, 2), 98765.43)
        owed = []
        for first, last in QUARTERS:
            owed.append(self.tax_booked(first, last))
            closing = self.close((first, last))
            self.assertEqual(self.on_accounts(self.vat_accounts, last), 0)
            self.assertEqual(closing.amount_total, owed[-1])
            self.assertEqual(self.company.tax_lock_date, last)
            self.assertEqual(closing.move_ids.date, last)
            line = closing.move_ids.line_ids.filtered("date_maturity")
            self.assertEqual(line.partner_id, self.office)
            self.assertEqual(
                line.account_id,
                self.group.tax_payable_account_id
                if owed[-1] > 0
                else self.group.tax_receivable_account_id,
            )
        self.assertLess(owed[-1], 0)
        self.assertEqual(-self.on_accounts(self.due_accounts), round(sum(owed), 2))

    def test_due_date(self):
        closing = self.close()
        self.assertEqual(closing.date_due, date(2025, 10, 31))
        self.assertFalse(closing.move_ids)
        self.assertEqual(self.company.tax_lock_date, Q1[1])
        self.book("out_invoice", Q2[0], 100)
        closing = self.close(Q2, date_due=date(2026, 1, 20))
        line = closing.move_ids.line_ids.filtered("date_maturity")
        self.assertEqual(line.date_maturity, date(2026, 1, 20))

    def test_twice_books_what_changed(self):
        self.book("out_invoice", Q1[0], 1000)
        closing = self.close()
        self.assertEqual(closing.amount_total, 150)
        self.close()
        self.assertEqual(len(closing.move_ids), 1)
        self.company.tax_lock_date = False
        self.book("out_invoice", Q1[1], 100)
        self.book("in_invoice", Q1[1], 40)
        self.close()
        self.assertEqual(len(closing.move_ids), 2)
        second = closing.move_ids.sorted("id")[-1]
        due = second.line_ids.filtered("date_maturity")
        self.assertEqual(due.balance, -9)
        self.assertEqual(closing.amount_total, 159)
        self.assertEqual(self.on_accounts(self.vat_accounts), 0)

    def test_late_entry_goes_in_the_next_period(self):
        self.book("out_invoice", Q1[0], 1000)
        self.close()
        late = self.book("in_invoice", Q1[0], 200)
        self.assertGreater(late.date, Q1[1])  # By Odoo, because of the lock date
        self.company.tax_lock_date = False
        self.book("out_invoice", Q1[1], 300)
        self.book("out_invoice", Q2[1], 10)
        closing = self.close(Q2)
        # 15% of 300 and 10, less the late bill of 200 that Odoo dated in this period
        self.assertEqual(closing.amount_total, 16.5)
        self.assertEqual(self.on_accounts(self.vat_accounts, Q2[1]), 0)

    def test_before_the_first_closing(self):
        """What is older than the first closing was reported elsewhere"""
        self.book("out_invoice", date(2025, 3, 1), 5000)
        self.book("out_invoice", Q1[0], 100)
        self.assertEqual(self.close().amount_total, 15)

    def test_rounded(self):
        self.book("out_invoice", Q1[0], 1000.33)  # 150.05
        closing = self.close(amount=150)
        self.assertEqual(closing.amount_total, 150)
        self.assertEqual(-self.on_accounts(self.due_accounts), 150)
        self.assertEqual(self.on_accounts(self.rounding), -0.05)
        self.assertEqual(self.on_accounts(self.vat_accounts), 0)
        self.book("in_invoice", Q2[0], 1000.33)
        closing = self.close(Q2, amount=-151)
        self.assertEqual(closing.amount_total, -151)
        self.assertEqual(self.on_accounts(self.rounding), -1)
        with self.assertRaisesRegex(UserError, "more than rounding"):
            closing.amount_filed = -200
            closing.action_post()

    def test_rounded_without_account(self):
        self.company.pan_tax_rounding_account_id = False
        self.book("out_invoice", Q1[0], 1000.33)
        with self.assertRaisesRegex(UserError, "Rounding Account"):
            self.close(amount=150)

    def test_tax_group_without_accounts(self):
        self.env["account.tax.group"].search([]).tax_payable_account_id = False
        self.book("out_invoice", Q1[0], 1000)
        with self.assertRaises(RedirectWarning):
            self.close()
        # A button is only for who can use it, and when there is a tax group to open
        self.env.user.group_ids -= self.env.ref("account.group_account_manager")
        with self.assertRaisesRegex(UserError, "Tax Payable Account"):
            self.close()

    def test_paid_in_advance(self):
        advance = self.make_account("Advance", "149990", "asset_current")
        self.group.advance_tax_payment_account_id = advance
        self.env["account.move"].create(
            {
                "date": Q1[0],
                "line_ids": [
                    Command.create({"account_id": advance.id, "balance": 100}),
                    Command.create({"account_id": self.rounding.id, "balance": -100}),
                ],
            }
        ).action_post()
        self.book("out_invoice", Q1[0], 1000)
        closing = self.close()
        self.assertEqual((closing.amount_booked, closing.amount_total), (150, 50))
        self.assertEqual(self.on_accounts(advance), 0)
        self.close()
        self.assertEqual(len(closing.move_ids), 1)
        self.assertEqual(self.close(Q2).amount_total, 0)

    def test_cash_basis_waits_for_the_payment(self):
        waiting = self.make_account(
            "Waiting", "259990", "liability_current", reconcile=True
        )
        self.company.tax_exigibility = True
        tax = self.sale.copy({"name": "Cash basis"})
        tax.write(
            {
                "tax_exigibility": "on_payment",
                "cash_basis_transition_account_id": waiting.id,
            }
        )
        invoice = self.book("out_invoice", Q1[0], 1000, tax)
        self.book("out_invoice", Q1[0], 200)
        self.assertEqual(self.close().amount_total, 30)
        self.assertEqual(self.on_accounts(waiting), -150)
        self.env["account.payment.register"].with_context(
            active_model="account.move", active_ids=invoice.ids
        ).create({"payment_date": Q2[0], "amount": 575})._create_payments()
        self.assertEqual(self.close(Q2).amount_total, 75)
        self.assertEqual(self.on_accounts(waiting), -75)
        self.assertEqual(self.on_accounts(self.vat_accounts), 0)

    def test_correction_by_hand(self):
        """A tax grid without a tax counts, an item without either does not"""
        account = self.vat_accounts[:1]
        tag = self.env["account.account.tag"].create(
            {
                "name": "grid",
                "applicability": "taxes",
                "country_id": self.company.account_fiscal_country_id.id,
            }
        )
        for tags, amount in ((tag, 12), (tag.browse(), 7)):
            self.env["account.move"].create(
                {
                    "date": Q1[0],
                    "line_ids": [
                        Command.create(
                            {
                                "account_id": account.id,
                                "balance": -amount,
                                "tax_tag_ids": [Command.set(tags.ids)],
                            }
                        ),
                        Command.create(
                            {"account_id": self.rounding.id, "balance": amount}
                        ),
                    ],
                }
            ).action_post()
        self.assertEqual(self.close().amount_total, 12)
        self.assertEqual(self.on_accounts(account), -7)

    def test_one_stop_shop_stays(self):
        oss = self.env.ref("l10n_eu_oss.tag_oss", raise_if_not_found=False)
        if not oss:
            self.skipTest("l10n_eu_oss is not installed")
        tax = self.sale.copy({"name": "19% DE", "amount": 19})
        tax.repartition_line_ids.tag_ids = [Command.set(oss.ids)]
        self.book("out_invoice", Q1[0], 100, tax)
        self.book("out_invoice", Q1[0], 100)
        self.assertEqual(self.close().amount_total, 15)
        self.assertEqual(self.on_accounts(self.vat_accounts), -19)

    def test_another_currency_for_the_books(self):
        """A company that keeps its books without cents"""
        yen = self.setup_other_currency("HUF", rounding=1.0)
        data = self.setup_other_company(name="Forint", currency_id=yen.id)
        self.env.user.company_ids |= data["company"]
        self.book("out_invoice", Q1[0], 12345, company=data)
        euro = self.setup_other_currency("EUR")
        self.book("in_invoice", Q1[0], 77.77, company=data, currency=euro)
        owed = self.tax_booked(*Q1, data["company"])
        closing = self.close(companies=data["company"])
        self.assertEqual(closing.amount_total, owed)
        self.assertEqual(closing.move_ids.company_currency_id, yen)

    # --- Paid, taken back, locked ----------------------------------------------------

    def pay(self, closing):
        due = closing.move_ids.line_ids.filtered("date_maturity")
        bank = self.company_data["default_journal_bank"].default_account_id
        payment = self.env["account.move"].create(
            {
                "date": date(2025, 10, 20),
                "line_ids": [
                    Command.create({"account_id": due.account_id.id, "balance": 100}),
                    Command.create({"account_id": bank.id, "balance": -100}),
                ],
            }
        )
        payment.action_post()
        (due | payment.line_ids.filtered(lambda ln: ln.balance > 0)).reconcile()
        return due

    def test_paid(self):
        account = self.make_account("VAT to pay", "259980", "liability_current")
        self.env["account.tax.group"].search([]).tax_payable_account_id = account
        self.book("out_invoice", Q1[0], 1000)
        closing = self.close()
        self.assertEqual(closing.amount_due, 150)
        due = self.pay(closing)
        self.assertEqual(closing.amount_due, 50)
        with self.assertRaisesRegex(UserError, "matched"):
            closing.action_draft()
        due.remove_move_reconcile()
        closing.action_draft()
        self.assertEqual(closing.amount_due, 0)

    def test_back_to_draft(self):
        self.book("out_invoice", Q1[0], 1000)
        closing = self.close()
        entry = closing.move_ids
        with self.assertRaisesRegex(UserError, "Reset that to draft"):
            entry.button_draft()
        with self.assertRaises(UserError):
            closing.unlink()
        with self.assertRaises(UserError):
            closing.date_to = Q2[1]
        closing.action_draft()
        self.assertFalse(entry.exists())
        self.assertEqual(self.on_accounts(self.vat_accounts), -150)
        self.assertEqual(self.company.tax_lock_date, Q1[1])
        self.company.restrictive_audit_trail = True
        closing.action_post()
        entry = closing.move_ids
        closing.action_draft()
        self.assertEqual(entry.state, "cancel")
        closing.action_post()
        self.assertEqual(self.on_accounts(self.vat_accounts), 0)
        self.assertEqual(-self.on_accounts(self.due_accounts), 150)
        self.assertEqual(closing.copy().state, "draft")

    def test_back_to_draft_in_a_locked_year(self):
        self.book("out_invoice", Q1[0], 1000)
        closing = self.close()
        entry = closing.move_ids
        self.company.fiscalyear_lock_date = date(2025, 12, 31)
        closing.action_draft()
        self.assertEqual(entry.state, "posted")
        self.assertGreater(entry.reversal_move_ids.date, date(2025, 12, 31))
        self.assertEqual(self.on_accounts(self.vat_accounts), -150)
        self.assertEqual(self.on_accounts(self.due_accounts), 0)
        closing.action_post()
        self.assertEqual(closing.amount_total, 150)
        # On the first day that is open
        self.assertEqual(max(closing.move_ids.mapped("date")), date(2026, 1, 1))
        self.assertEqual(self.on_accounts(self.vat_accounts), 0)

    def test_reversed_by_hand(self):
        self.book("out_invoice", Q1[0], 1000)
        closing = self.close()
        entry = closing.move_ids
        wizard = (
            self.env["account.move.reversal"]
            .with_context(active_model="account.move", active_ids=entry.ids)
            .create({"date": Q1[1], "journal_id": entry.journal_id.id})
        )
        for button in (
            wizard.refund_moves,
            wizard.modify_moves,
            entry.button_draft,
            entry.button_cancel,
        ):
            with self.assertRaisesRegex(UserError, "Reset that"), self.cr.savepoint():
                button()
        self.env.invalidate_all()
        self.assertEqual(-self.on_accounts(self.due_accounts), 150)
        # Reversed by the reset, in a locked year: that reversal stays too
        self.company.fiscalyear_lock_date = date(2025, 12, 31)
        closing.action_draft()
        back = entry.reversal_move_ids
        self.assertEqual(self.on_accounts(self.due_accounts), 0)
        closing.action_post()
        for button in (back._reverse_moves, back.button_draft, entry._reverse_moves):
            with self.assertRaisesRegex(UserError, "Reset that"), self.cr.savepoint():
                button()
        self.env.invalidate_all()
        self.assertEqual(-self.on_accounts(self.due_accounts), 150)
        self.assertEqual(self.on_accounts(self.vat_accounts), 0)

    def test_the_lock_does_not_go_back(self):
        self.company.tax_lock_date = date(2026, 6, 30)
        self.close()
        self.assertEqual(self.company.tax_lock_date, date(2026, 6, 30))

    def test_in_order(self):
        first = self.close(Q1)
        with self.assertRaisesRegex(UserError, "Close the period from"):
            self.close(QUARTERS[2])
        self.close(Q2)
        with self.assertRaisesRegex(UserError, "Reset .* first"):
            first.action_draft()
        with self.assertRaisesRegex(UserError, "Reset .* first"):
            first.action_post()
        with self.assertRaisesRegex(UserError, "There is a closing already"):
            self.close((Q2[0], date(2025, 10, 31)))

    def test_the_form(self):
        with freeze_time("2025-11-03"), Form(self.Closing) as form:
            self.assertEqual((form.date_from, form.date_to), Q1)
        closing = form.record
        self.book("in_invoice", Q1[0], 1003.33)
        closing.invalidate_recordset()
        with Form(closing) as form:
            form.is_rounded = True
            self.assertEqual(form.amount_filed, -151)
            form.amount_filed = -150
        closing.action_post()
        self.assertEqual(closing.amount_total, -150)
        new = self.Closing.new(self.Closing.default_get(list(self.Closing._fields)))
        self.assertEqual((new.date_from, new.date_to), Q2)

    # --- Companies -------------------------------------------------------------------

    def test_branches(self):
        """A branch is on the return of the company, unless it has a VAT number"""
        self.company.vat = "US123"
        self.company.child_ids = [
            Command.create({"name": "Branch"}),
            Command.create({"name": "Own number", "vat": "US456"}),
        ]
        branch, own = self.company.child_ids
        self.env.user.company_ids |= branch | own
        self.cr.precommit.run()
        for company, amount in ((self.company, 100), (branch, 200), (own, 400)):
            self.book(
                "out_invoice",
                Q1[0],
                amount,
                company={**self.company_data, "company": company},
            )
        with Form(self.Closing.with_company(self.company)) as form:
            form.date_from, form.date_to = Q1
        closing = form.record
        self.assertEqual(closing.company_ids, self.company | branch)
        closing.action_post()
        self.assertEqual(closing.amount_total, 45)
        self.assertEqual(len(closing.move_ids), 1)
        self.assertEqual(
            self.on_accounts(self.vat_accounts, company=self.company | branch), 0
        )
        self.assertEqual(self.on_accounts(self.vat_accounts, company=own), -60)
        # The branch is locked with the company, the other one is not
        self.assertEqual(branch._get_user_lock_date("tax_lock_date"), Q1[1])
        # And one that files itself
        closing = self.close(companies=own)
        self.assertEqual(closing.amount_total, 60)
        self.assertEqual(closing.move_ids.company_id, own)

    def set_up_members(self):
        data = self.setup_other_company(name="Member")
        self.env.user.company_ids |= data["company"]
        self.book("out_invoice", Q1[0], 1000)
        self.book("out_invoice", Q1[0], 500.33, company=data)
        return data

    def test_members_of_a_group(self):
        data = self.set_up_members()
        member = data["company"]
        both = self.company | member
        closing = self.close(companies=both, amount=225)
        self.assertEqual(len(closing.move_ids), 2)
        accounts = (
            data["default_tax_sale"] | self.sale
        ).repartition_line_ids.account_id
        self.assertEqual(self.on_accounts(accounts, company=both), 0)
        self.assertEqual(-self.on_accounts(self.due_accounts), 225)
        self.assertEqual(member.tax_lock_date, Q1[1])
        between = self.sql(
            """SELECT ml.balance FROM account_move_line ml
                 JOIN account_move m ON m.id = ml.move_id
                WHERE m.pan_tax_closing_id = %s AND ml.partner_id IN %s
             ORDER BY ml.balance""",
            closing.id,
            tuple(both.partner_id.ids),
        )
        self.assertEqual(between, [-75.05, 75.05])
        # The next period of the main company alone
        alone = self.Closing.create(
            {
                "company_id": self.company.id,
                "company_ids": [Command.set(self.company.ids)],
                "date_from": Q2[0],
                "date_to": Q2[1],
            }
        )
        self.assertEqual(alone.amount_booked, 0)
        closing.action_draft()
        self.assertEqual(self.on_accounts(accounts, company=both), -225.05)

    def test_member_that_is_not_selected(self):
        """Selected or not, its amounts count; without access nobody can post"""
        member = self.set_up_members()["company"]
        both = self.company | member
        Closing = self.Closing.with_context(allowed_company_ids=self.company.ids)
        user = new_test_user(
            self.env,
            "one.company",
            "account.group_account_user",
            company_id=self.company.id,
            company_ids=[Command.set(self.company.ids)],
        )
        closing = Closing._pan_close(both, *Q1)
        closing.action_draft()
        self.env.flush_all()
        self.env.invalidate_all()
        with self.assertRaisesRegex(UserError, "Member"):
            closing.with_user(user).action_post()
        self.env.invalidate_all()
        # The screen of who selected one company
        self.assertEqual(closing.with_user(user).company_ids, self.company)
        self.env.invalidate_all()
        closing.action_post()
        self.assertEqual(closing.amount_total, 225.05)

    def test_member_in_another_currency(self):
        data = self.setup_other_company(
            name="Abroad", currency_id=self.setup_other_currency("EUR").id
        )
        self.env.user.company_ids |= data["company"]
        with self.assertRaisesRegex(UserError, "another currency"):
            self.close(companies=self.company | data["company"])

    # --- Who -------------------------------------------------------------------------

    def test_roles(self):
        self.book("out_invoice", Q1[0], 1000)
        users = {
            role: new_test_user(self.env, role, f"account.group_account_{role}")
            for role in ("invoice", "readonly", "user", "manager")
        }
        for role in ("user", "manager"):
            closing = self.Closing.with_user(users[role])._pan_close(self.company, *Q1)
            self.assertEqual(closing.amount_total, 150)
            closing.action_draft()
        closing = closing.with_user(users["readonly"])
        self.assertEqual(closing.amount_booked, 150)
        for action in ("action_post", "unlink"):
            with self.assertRaises(AccessError):
                getattr(closing, action)()
        with self.assertRaises(AccessError):
            closing.with_user(users["invoice"]).read(["state"])
        other = self.setup_other_company(name="Other")["company"]
        stranger = new_test_user(
            self.env,
            "stranger",
            "account.group_account_manager",
            company_id=other.id,
            company_ids=[Command.set(other.ids)],
        )
        self.assertFalse(self.Closing.with_user(stranger).search([]))

    def test_link_of_another_company(self):
        """And what has a link from before is not taken back"""
        self.book("out_invoice", Q1[0], 1000)
        closing = self.close()
        self.assertEqual(closing.move_ids.create_uid, self.env.user)
        other = self.setup_other_company(name="Other")
        invoice = self.book("out_invoice", Q1[0], 70, company=other)
        with self.assertRaises(UserError):
            invoice.sudo().pan_tax_closing_id = closing
        mine = self.book("out_invoice", Q2[0], 70)
        self.env.cr.execute(
            "UPDATE account_move SET pan_tax_closing_id = %s WHERE id IN %s",
            [closing.id, (invoice + mine)._ids],
        )
        self.env.invalidate_all()
        closing.action_draft()
        for move in invoice, mine:
            self.assertEqual(move.state, "posted")
            self.assertFalse(move.reversal_move_ids)

    def test_period_that_is_not_over(self):
        """The tax lock date never goes into the future"""
        user = new_test_user(self.env, "early", "account.group_account_user")
        self.book("out_invoice", "2026-07-05", 1000)
        for period in (
            ("2026-07-01", "2026-07-31"),
            ("2026-07-01", "2026-07-10"),
            ("2026-07-01", "2027-12-31"),
        ):
            with self.assertRaisesRegex(UserError, "can be closed after"):
                self.Closing.with_user(user)._pan_close(self.company, *period)
        self.env.invalidate_all()
        self.assertFalse(self.company.tax_lock_date)
        # The day before is fine: a company that stopped on the 9th
        closing = self.Closing.with_user(user)._pan_close(
            self.company, "2026-07-01", "2026-07-09"
        )
        self.assertEqual(closing.amount_total, 150)
        self.assertEqual(self.company.tax_lock_date, date(2026, 7, 9))

    def test_running_period_is_not_proposed(self):
        self.close(("2026-04-01", "2026-06-30"))
        with Form(self.Closing) as form:
            self.assertEqual(form.date_from, date(2026, 7, 1))
            self.assertFalse(form.date_to)
            form.date_to = "2026-07-31"

    def test_state_not_by_hand(self):
        """Draft by a call from outside: it could be deleted, and the entry would stay"""
        self.book("out_invoice", Q1[0], 1000)
        user = new_test_user(self.env, "by_hand", "account.group_account_user")
        closing = self.close().with_user(user)
        for vals in (
            {"state": "draft"},
            {"move_ids": [Command.clear()]},
            {"line_ids": [Command.clear()]},
        ):
            with self.assertRaisesRegex(UserError, "with the buttons only"):
                closing.write(vals)
        with self.assertRaisesRegex(UserError, "with the buttons only"):
            closing.move_ids.pan_tax_closing_id = False
        for Closing in (
            self.Closing.with_user(user),
            self.Closing.with_user(user).with_context(default_state="posted"),
        ):
            vals = {"date_from": Q1[0], "date_to": Q1[1]}
            if "default_state" not in Closing.env.context:
                vals["state"] = "posted"
            with self.assertRaisesRegex(UserError, "with the buttons only"):
                Closing.create(vals)
        with self.assertRaises(UserError):
            closing.unlink()
        self.assertTrue(closing.move_ids)
        closing.action_draft()
        closing.unlink()


@tagged("post_install", "-at_install")
@freeze_time("2026-07-10")
class TestBelgium(AccountTestInvoicingCommon):
    """Another chart: 4512 to pay and 4112 to reclaim, without a setting"""

    @classmethod
    @AccountTestInvoicingCommon.setup_country("be")
    def setUpClass(cls):
        super().setUpClass()

    def test_to_pay_and_to_reclaim(self):
        company = self.company_data["company"]
        if not (company.chart_template or "").startswith("be"):
            self.skipTest("l10n_be is not installed")
        for kind, amount, period, code, owed in (
            ("out_invoice", 1000, QUARTERS[2], "4512", 210),
            ("in_invoice", 400, QUARTERS[3], "4112", -84),
        ):
            use = "sale" if kind == "out_invoice" else "purchase"
            move = self.env["account.move"].create(
                {
                    "move_type": kind,
                    "partner_id": self.partner_a.id,
                    "invoice_date": period[0],
                    "date": period[0],
                    "invoice_line_ids": [
                        Command.create(
                            {
                                "name": "x",
                                "price_unit": amount,
                                "tax_ids": self.company_data[f"default_tax_{use}"].ids,
                            }
                        )
                    ],
                }
            )
            move.action_post()
            closing = self.env["pan.tax.closing"]._pan_close(company, *period)
            self.assertEqual(closing.amount_total, owed)
            due = closing.move_ids.line_ids.filtered("date_maturity")
            self.assertTrue(due.account_id.code.startswith(code), due.account_id.code)
