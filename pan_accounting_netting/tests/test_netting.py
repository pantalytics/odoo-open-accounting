# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""A customer who is a vendor. What is booked is read with SQL, what it should be is
counted by hand from amounts and rates."""

from freezegun import freeze_time

from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, new_test_user, tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


@tagged("post_install", "-at_install")
@freeze_time("2026-06-30")
class TestNetting(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        cls.receivable = cls.company_data["default_account_receivable"]
        cls.payable = cls.company_data["default_account_payable"]
        # foreign units per unit of the company's currency
        cls.foreign = cls.setup_other_currency(
            "EUR", rates=[("2026-01-01", 2.0), ("2026-05-01", 4.0), ("2026-06-15", 5.0)]
        )
        cls.bookkeeper = new_test_user(
            cls.env,
            login="netting",
            groups="base.group_user,account.group_account_user",
            company_id=cls.company.id,
        )

    def invoice(self, kind, amount, day="2026-03-01", currency=None, partner=None):
        move = self.env["account.move"].create(
            {
                "move_type": kind,
                "partner_id": (partner or self.partner_a).id,
                "invoice_date": day,
                "date": day,
                "ref": "x",
                "currency_id": (currency or self.company.currency_id).id,
                "invoice_line_ids": [
                    Command.create(
                        {"name": "x", "price_unit": amount, "tax_ids": False}
                    )
                ],
            }
        )
        move.action_post()
        return move

    def items(self, *moves):
        return self.env["account.move.line"].concat(
            *(
                move.line_ids.filtered(
                    lambda line: (
                        line.account_type in ("asset_receivable", "liability_payable")
                    )
                )
                for move in moves
            )
        )

    def wizard(self, items):
        return Form(
            self.env["account.move.make.netting"]
            .with_user(self.bookkeeper)
            .with_context(active_model="account.move.line", active_ids=items.ids)
        )

    def net(self, *moves):
        wizard = self.wizard(self.items(*moves)).save()
        return self.env["account.move"].browse(wizard.button_compensate()["res_id"])

    def booked(self, move):
        self.env.flush_all()
        self.env.cr.execute(
            """SELECT account_id, amount_currency::float8, balance::float8
                 FROM account_move_line WHERE move_id = %s ORDER BY balance""",
            (move.id,),
        )
        return self.env.cr.fetchall()

    def left(self):
        """What is on the two accounts after everything, in both currencies"""
        self.env.flush_all()
        self.env.cr.execute(
            """SELECT account_id, SUM(amount_currency)::float8, SUM(balance)::float8
                 FROM account_move_line
                WHERE account_id IN %s AND parent_state = 'posted'
             GROUP BY account_id""",
            ((self.receivable.id, self.payable.id),),
        )
        found = {account: tuple(rest) for account, *rest in self.env.cr.fetchall()}
        return found[self.receivable.id], found[self.payable.id]

    def test_a_part(self):
        sale = self.invoice("out_invoice", 1000)
        bills = [self.invoice("in_invoice", amount) for amount in (250, 150)]
        form = self.wizard(self.items(sale, *bills))
        self.assertEqual(
            (form.pan_amount, form.balance, form.balance_type), (400, 600, "receive")
        )
        move = self.net(sale, *bills)
        self.assertEqual(
            self.booked(move),
            [(self.receivable.id, -400, -400), (self.payable.id, 400, 400)],
        )
        self.assertEqual(move.state, "posted")
        self.assertEqual(move.line_ids.partner_id, self.partner_a)
        self.assertEqual(sale.amount_residual, 600)
        self.assertEqual([bill.amount_residual for bill in bills], [0, 0])
        self.assertEqual(sale.payment_state, "partial")

    def test_a_date_before_the_bill(self):
        sale = self.invoice("out_invoice", 80, "2026-03-01")
        bill = self.invoice("in_invoice", 80, "2026-05-10")
        form = self.wizard(self.items(sale, bill))
        form.date = "2026-05-09"
        wizard = form.save()
        with self.assertRaisesRegex(UserError, "05/10/2026"):
            wizard.button_compensate()
        self.assertEqual(sale.amount_residual, 80)
        wizard.date = "2026-05-10"
        wizard.button_compensate()
        self.assertEqual((sale.amount_residual, bill.amount_residual), (0, 0))

    def test_a_bigger_bill(self):
        sale, bill = self.invoice("out_invoice", 80), self.invoice("in_invoice", 100.25)
        form = self.wizard(self.items(sale, bill))
        self.assertEqual((form.balance, form.balance_type), (20.25, "pay"))
        self.net(sale, bill)
        self.assertEqual((sale.amount_residual, bill.amount_residual), (0, 20.25))

    def test_other_currency(self):
        """1,000 at 2 and 400 at 4, netted at 5: 400 of the foreign money goes on both
        sides, whatever the rates were"""
        sale = self.invoice("out_invoice", 1000, "2026-03-01", self.foreign)
        bill = self.invoice("in_invoice", 400, "2026-05-10", self.foreign)
        form = self.wizard(self.items(sale, bill))
        self.assertEqual((form.pan_amount, form.balance), (400, 600))
        move = self.net(sale, bill)
        self.assertEqual(
            self.booked(move),
            [(self.receivable.id, -400, -80), (self.payable.id, 400, 80)],
        )
        self.assertEqual((sale.amount_residual, bill.amount_residual), (600, 0))
        # 600 is left at the rate of the invoice, and nothing on the side of the vendor
        self.assertEqual(self.left(), ((600, 300), (0, 0)))
        # The sale lost 400/2 - 400/5 = 120, the bill gained 400/4 - 400/5 = 20
        self.env.cr.execute(
            """SELECT SUM(balance)::float8 FROM account_move_line
                WHERE parent_state = 'posted' AND account_id IN %s""",
            (
                (
                    self.company.income_currency_exchange_account_id.id,
                    self.company.expense_currency_exchange_account_id.id,
                ),
            ),
        )
        self.assertEqual(self.env.cr.fetchone()[0], 100)

    def test_other_currency_of_many_items(self):
        """Cents that do not divide: the entry balances and the smaller side is gone"""
        sales = [
            self.invoice("out_invoice", amount, day, self.foreign)
            for amount, day in ((33.33, "2026-03-01"), (66.68, "2026-05-10"))
        ]
        bills = [
            self.invoice("in_invoice", amount, day, self.foreign)
            for amount, day in ((0.07, "2026-03-01"), (49.95, "2026-06-20"))
        ]
        self.net(*sales, *bills)
        self.assertEqual([bill.amount_residual for bill in bills], [0, 0])
        self.assertAlmostEqual(
            sum(sale.amount_residual for sale in sales), 100.01 - 50.02, 2
        )
        self.assertEqual(self.left()[1], (0, 0))

    def test_refused(self):
        sale, bill = self.invoice("out_invoice", 10), self.invoice("in_invoice", 10)
        dollars = self.invoice("in_invoice", 10, currency=self.foreign)
        other = self.invoice("in_invoice", 10, partner=self.partner_b)
        refund = self.invoice("in_refund", 10)
        paid = self.invoice("in_invoice", 10)
        self.net(self.invoice("out_invoice", 10), paid)
        for moves, message in (
            ((sale,), "one contact"),
            ((sale, sale), "one contact"),
            ((sale, other), "one contact"),
            ((sale, paid), "still open"),
            ((sale, dollars), "one currency"),
            ((sale, refund), "nothing to net"),
        ):
            with self.assertRaisesRegex(UserError, message):
                self.wizard(self.items(*moves))
        bill.button_draft()
        with self.assertRaisesRegex(UserError, "posted"):
            self.wizard(self.items(sale, bill))

    def test_undo(self):
        """Without the entry the invoice and the bill are open again"""
        sale, bill = self.invoice("out_invoice", 10), self.invoice("in_invoice", 10)
        move = self.net(sale, bill)
        self.assertEqual((sale.amount_residual, bill.amount_residual), (0, 0))
        move.button_draft()
        move.unlink()
        self.assertEqual((sale.amount_residual, bill.amount_residual), (10, 10))

    def test_locked(self):
        """In a locked period the entry goes to the first open day, as every entry"""
        sale, bill = self.invoice("out_invoice", 10), self.invoice("in_invoice", 10)
        wizard = self.wizard(self.items(sale, bill))
        wizard.date = "2026-03-31"
        wizard = wizard.save()
        self.company.fiscalyear_lock_date = "2026-05-31"
        move = self.env["account.move"].browse(wizard.button_compensate()["res_id"])
        self.assertGreater(str(move.date), "2026-05-31")

    def test_company_of_the_items(self):
        """Somebody who works in another company at the moment"""
        other = self.setup_other_company(name="Second")["company"]
        self.bookkeeper.company_ids += other
        items = self.items(
            self.invoice("out_invoice", 10), self.invoice("in_invoice", 10)
        )
        wizard = Form(
            self.env["account.move.make.netting"]
            .with_user(self.bookkeeper)
            .with_context(
                active_ids=items.ids,
                allowed_company_ids=(other + self.company).ids,
            )
        ).save()
        self.assertEqual(wizard.company_id, self.company)
        move = self.env["account.move"].browse(wizard.button_compensate()["res_id"])
        self.assertEqual(move.company_id, self.company)

    def test_dutch(self):
        self.env["res.lang"]._activate_lang("nl_NL")
        self.env["ir.module.module"].search(
            [("name", "in", ("account_netting", "pan_accounting_netting"))]
        )._update_translations(["nl_NL"])
        action = self.env.ref("account_netting.act_account_move_make_netting")
        self.assertEqual(
            action.with_context(lang="nl_NL").name,
            "Debiteuren en crediteuren verrekenen",
        )

    def test_rights(self):
        items = self.items(
            self.invoice("out_invoice", 10), self.invoice("in_invoice", 10)
        )
        action = self.env.ref("account_netting.act_account_move_make_netting")
        for number, (group, allowed) in enumerate(
            (
                ("account.group_account_invoice", False),
                ("account.group_account_readonly", False),
                ("account.group_account_user", True),
                ("account.group_account_manager", True),
            )
        ):
            user = new_test_user(
                self.env, f"netting_{number}", group, company_id=self.company.id
            )
            actions = (
                self.env["ir.actions.actions"]
                .with_user(user)
                .get_bindings("account.move.line")
            )
            self.assertEqual(
                action.id in [one["id"] for one in actions.get("action", ())], allowed
            )
            Wizard = self.env["account.move.make.netting"].with_user(user)
            if not allowed:
                with self.assertRaises(AccessError):
                    Wizard.with_context(active_ids=items.ids).create({})
