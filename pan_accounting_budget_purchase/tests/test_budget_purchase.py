# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""What is committed is added up here from the orders and bills as they were typed in."""

import random
from datetime import date
from fractions import Fraction

from odoo import Command
from odoo.tests import Form, new_test_user, tagged

from odoo.addons.pan_accounting_budget_analytic.tests.test_budget_analytic import (
    BudgetCommon,
)

from .. import hooks


@tagged("post_install", "-at_install")
class TestBudgetPurchase(BudgetCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.unit = cls.env.ref("uom.product_uom_unit")
        cls.dozen = cls.env.ref("uom.product_uom_dozen")
        cls.product_a.write(
            {"supplier_taxes_id": [Command.clear()], "purchase_method": "purchase"}
        )
        tax_account = cls.company_data["default_account_tax_purchase"]
        half = [
            Command.create({"repartition_type": "base"}),
            Command.create(
                {
                    "repartition_type": "tax",
                    "factor_percent": 50,
                    "account_id": tax_account.id,
                }
            ),
            Command.create({"repartition_type": "tax", "factor_percent": 50}),
        ]
        cls.half_tax = cls.env["account.tax"].create(
            {
                "name": "20% half",
                "amount": 20,
                "type_tax_use": "purchase",
                "company_id": cls.company.id,
                "invoice_repartition_line_ids": half,
                "refund_repartition_line_ids": half,
            }
        )
        cls.half_tax.invoice_repartition_line_ids[-1].use_in_tax_closing = False
        cls.half_tax.refund_repartition_line_ids[-1].use_in_tax_closing = False

    def order(self, price, distribution, qty=1, day="2024-03-01", confirm=True, **vals):
        currency = vals.pop("currency", self.company.currency_id)
        order = self.env["purchase.order"].create(
            {
                "partner_id": self.partner_a.id,
                "company_id": self.company.id,
                "currency_id": currency.id,
                "date_order": f"{day} 10:00:00",
                "order_line": [
                    Command.create(
                        {
                            "product_id": self.product_a.id,
                            "product_qty": qty,
                            "price_unit": price,
                            "tax_ids": [],
                            "analytic_distribution": distribution,
                            **vals,
                        }
                    )
                ],
            }
        )
        if confirm:
            order.button_confirm()
            order.date_approve = f"{day} 10:00:00"
        return order

    def bill(
        self, order, qty, price=None, day="2024-04-01", post=True, refund=False, **v
    ):
        line = order.order_line[:1]
        move = self.env["account.move"].create(
            {
                "move_type": "in_refund" if refund else "in_invoice",
                "partner_id": order.partner_id.id,
                "company_id": order.company_id.id,
                "currency_id": order.currency_id.id,
                "invoice_date": day,
                "date": day,
                "invoice_line_ids": [
                    Command.create(
                        {
                            "product_id": self.product_a.id,
                            "product_uom_id": line.product_uom_id.id,
                            "quantity": qty,
                            "price_unit": line.price_unit if price is None else price,
                            "tax_ids": [Command.set(line.tax_ids.ids)],
                            "purchase_line_id": line.id,
                            "analytic_distribution": line.analytic_distribution,
                            **v,
                        }
                    )
                ],
            }
        )
        if post:
            move.action_post()
        return move

    def amounts(self, budget):
        self.achieved(budget)
        lines = budget.crossovered_budget_line_ids
        return [
            (round(line.practical_amount, 2), round(line.committed_amount, 2))
            for line in lines
        ]

    def test_random_orders(self):
        """Orders in units and dozens, in two currencies, with a tax that is recovered for
        half, on parts of accounts, billed in parts, credited, in draft, cancelled, before
        and after the period."""
        rng = random.Random(7)
        period = (date(2024, 2, 1), date(2024, 9, 30))
        shares_of = [
            {self.key(self.a): 100},
            {self.key(self.a): 25, self.key(self.b): 75},
            {self.key(self.b, self.sales): 50},
            {self.key(self.a, self.sales): 50, self.key(self.a, self.shop): 25},
        ]
        wanted = [{self.a.id}, {self.b.id}, {self.sales.id}, {self.a.id, self.sales.id}]
        achieved, ordered = [Fraction(0)] * 4, [Fraction(0)] * 4

        def add(totals, amount, distribution):
            for i, accounts in enumerate(wanted):
                for key, percent in distribution.items():
                    if accounts <= set(map(int, key.split(","))):
                        totals[i] += amount * percent / 100

        def rate(day):
            return 4 if day >= date(2024, 7, 1) else 2

        for number in range(40):
            distribution = rng.choice(shares_of)
            day = date(2024, rng.randint(1, 12), 15)
            foreign, dozens = rng.random() < 0.4, rng.random() < 0.4
            taxed = rng.random() < 0.4
            each = rng.randint(1, 20) * 40  # of one unit, own currency
            qty = rng.randint(1, 6)  # in the unit of the order
            size = 12 if dozens else 1
            confirm = rng.random() < 0.85
            order = self.order(
                each * size * (rate(day) if foreign else 1),
                distribution,
                qty=qty,
                day=str(day),
                confirm=confirm,
                product_uom_id=(self.dozen if dozens else self.unit).id,
                tax_ids=[Command.set(self.half_tax.ids if taxed else [])],
                **({"currency": self.foreign} if foreign else {}),
            )
            extra = Fraction(11, 10) if taxed else 1
            left = Fraction(qty * size)
            if confirm:
                for _ in range(rng.randint(0, 3)):
                    units = rng.randint(1, max(int(left), 1))
                    bill_day = date(2024, rng.randint(1, 12), 20)
                    refund = left < qty * size and rng.random() < 0.3
                    post = rng.random() < 0.7
                    if refund:
                        units = min(units, qty * size - int(left)) or 1
                    price = each * (rate(bill_day) if foreign else 1)
                    self.bill(
                        order,
                        units,
                        price=price,
                        day=str(bill_day),
                        post=post,
                        refund=refund,
                        product_uom_id=self.unit.id,
                    )
                    if post:
                        left += units if refund else -units
                        if period[0] <= bill_day <= period[1]:
                            sign = -1 if refund else 1
                            add(achieved, sign * units * each * extra, distribution)
            if number % 10 == 9 and confirm and left == qty * size:
                order.invoice_ids.filtered(lambda m: m.state == "draft").unlink()
                order.button_cancel()
            elif confirm and period[0] <= day <= period[1]:
                add(ordered, max(left, 0) * each * extra, distribution)
        budget = self.budget(
            [
                ({self.col_p: self.a.id}, 1),
                ({self.col_p: self.b.id}, 1),
                ({self.col_d: self.sales.id}, 1),
                ({self.col_p: self.a.id, self.col_d: self.sales.id}, 1),
            ],
            *map(str, period),
        )
        self.assertTrue(all(achieved) and all(ordered))
        self.assertEqual(
            self.amounts(budget),
            [
                (round(float(done), 2), round(float(done + open_), 2))
                for done, open_ in zip(achieved, ordered)
            ],
        )
        net = self.budget([({self.col_p: self.a.id}, 1)], *map(str, period))
        net.action_budget_draft()
        net.budget_type = "both"
        net.action_budget_confirm()
        self.assertEqual(
            self.amounts(net),
            [
                (
                    round(float(-achieved[0]), 2),
                    round(float(-achieved[0] - ordered[0]), 2),
                )
            ],
        )

    def test_order_to_bill(self):
        """The commitment turns into costs; another price on the bill is what counts."""
        budget = self.budget([({self.col_p: self.a.id}, 1000)])
        order = self.order(100, {self.key(self.a): 100}, qty=4, confirm=False)
        self.assertEqual(self.amounts(budget), [(0, 0)])
        order.button_confirm()
        order.date_approve = "2024-03-01"
        self.assertEqual(self.amounts(budget), [(0, 400)])
        bill = self.bill(order, 1, price=110, post=False)
        self.assertEqual(self.amounts(budget), [(0, 400)])
        bill.action_post()
        self.assertEqual(self.amounts(budget), [(110, 410)])
        self.bill(order, 5)
        self.assertEqual(self.amounts(budget), [(610, 610)])
        self.bill(order, 5, refund=True)
        self.assertEqual(self.amounts(budget), [(110, 410)])
        order.order_line.product_qty = 1
        self.assertEqual(self.amounts(budget), [(110, 110)])

    def credit(self, bill, **vals):
        """The Credit Note button on a bill, and what is typed on it before posting"""
        wizard = (
            self.env["account.move.reversal"]
            .with_context(active_model="account.move", active_ids=bill.ids)
            .create({"date": "2024-05-01", "journal_id": bill.journal_id.id})
        )
        note = self.env["account.move"].browse(wizard.refund_moves()["res_id"])
        note.invoice_line_ids.write(vals)
        note.invoice_date = "2024-05-01"
        note.action_post()
        return note

    def test_credit_note_for_the_price(self):
        """What a lower price gives back is no reason to expect another bill"""
        full = {self.key(self.a): 100}
        for bill_price, note, wanted, over in (
            (100, {"price_unit": 10}, (900, 900), False),
            (100, {"quantity": 3}, (700, 1000), False),
            # The bill was dearer: goods go back at the price of the bill, or the order
            (110, {"quantity": 3}, (770, 1070), False),
            (110, {"quantity": 3, "price_unit": 100}, (800, 1100), False),
            (110, {"price_unit": 10}, (1000, 1000), False),
        ):
            with self.subTest(price=bill_price, note=note):
                budget = self.budget([({self.col_p: self.a.id}, 1500)])
                order = self.order(100, full, qty=10)
                self.credit(self.bill(order, 10, price=bill_price), **note)
                self.assertEqual(self.amounts(budget), [wanted])
                left = Fraction(wanted[1] - wanted[0], 1000)
                self.assertAlmostEqual(
                    order.order_line._pan_unbilled(), float(left), places=6
                )
                more = self.order(300, full, confirm=False)
                self.assertEqual(more.order_line.pan_over_budget, over)
                budget.action_budget_cancel()
                (order.invoice_ids | order.invoice_ids.reversal_move_ids).button_draft()
                order.invoice_ids.button_cancel()
                order.button_cancel()

    def test_credit_note_in_dozens_and_dollars(self):
        budget = self.budget([({self.col_p: self.a.id}, 5000)])
        order = self.order(
            2400,
            {self.key(self.a): 100},
            qty=1,
            product_uom_id=self.dozen.id,
            currency=self.foreign,
        )
        # 12 pieces of 200 at 2 to 1 are 1,200
        bill = self.bill(order, 12, price=200, product_uom_id=self.unit.id)
        self.assertEqual(self.amounts(budget), [(1200, 1200)])
        self.credit(bill, price_unit=20)
        self.assertEqual(self.amounts(budget), [(1080, 1080)])
        self.credit(bill, quantity=3)
        self.assertEqual(self.amounts(budget), [(780, 1080)])

    def test_cancelled(self):
        budget = self.budget([({self.col_p: self.a.id}, 1000)])
        order = self.order(100, {self.key(self.a): 100})
        self.assertEqual(self.amounts(budget), [(0, 100)])
        order.button_cancel()
        self.assertEqual(self.amounts(budget), [(0, 0)])

    def test_revenue_and_balance_sheet(self):
        """An order is no revenue. Nor a cost, when its bill goes to the balance sheet; with
        a budgetary position the accounts of that count."""
        line = [({self.col_p: self.a.id}, 1000)]
        asset = self.company_data["default_account_assets"].copy()
        position = self.env["account.budget.post"].create(
            {
                "name": "Investments",
                "company_id": self.company.id,
                "account_ids": [Command.set(asset.ids)],
            }
        )
        revenue = self.budget(line, budget_type="revenue")
        costs = self.budget(line)
        invest, ledger = (
            self.budget([({**values, "general_budget_id": position.id}, 1000)])
            for values in ({self.col_p: self.a.id}, {})
        )
        self.order(100, {self.key(self.a): 100})
        self.assertEqual(self.amounts(revenue), [(0, 0)])
        self.assertEqual(self.amounts(costs), [(0, 100)])
        self.assertEqual(self.amounts(invest), [(0, 0)])
        self.product_a.with_company(self.company).property_account_expense_id = asset
        self.order(30, {self.key(self.a): 100})
        self.order(7, False)
        self.assertEqual(self.amounts(costs), [(0, 100)])
        self.assertEqual(self.amounts(invest), [(0, 30)])
        self.assertEqual(self.amounts(ledger), [(0, 37)])

    def test_down_payment(self):
        budget = self.budget([({self.col_p: self.a.id}, 2000)])
        order = self.order(1000, {self.key(self.a): 100})
        down = self.env["account.move"].create(
            {
                "move_type": "in_invoice",
                "partner_id": order.partner_id.id,
                "company_id": self.company.id,
                "invoice_date": "2024-03-05",
                "date": "2024-03-05",
                "invoice_line_ids": [
                    Command.create(
                        {
                            "name": "Down payment",
                            "account_id": self.expense.id,
                            "price_unit": 300,
                            "tax_ids": [],
                            "analytic_distribution": {self.key(self.a): 100},
                        }
                    )
                ],
            }
        )
        self.env["bill.to.po.wizard"].with_context(
            active_ids=[-down.invoice_line_ids.id]
        ).create(
            {"purchase_order_id": order.id, "partner_id": order.partner_id.id}
        ).action_add_downpayment()
        self.assertTrue(down.invoice_line_ids.purchase_line_id.is_downpayment)
        down.action_post()
        self.assertEqual(self.amounts(budget), [(300, 1000)])
        order.action_create_invoice()
        final = order.invoice_ids - down
        final.invoice_date = final.date = "2024-04-01"
        final.invoice_line_ids.filtered("is_downpayment").analytic_distribution = {
            self.key(self.a): 100
        }
        final.action_post()
        self.assertEqual(self.amounts(budget), [(1000, 1000)])

    def test_red_line(self):
        budget = self.budget(
            [({self.col_p: self.a.id}, 500), ({self.col_p: self.b.id}, 5000)]
        )
        self.entry(100, {self.key(self.a): 100})
        order = self.order(400, {self.key(self.a): 100}, confirm=False)
        self.assertFalse(order.order_line.pan_over_budget)
        with Form(order) as form:
            with form.order_line.edit(0) as line:
                line.price_unit = 400.01
                self.assertTrue(line.pan_over_budget)
                line.analytic_distribution = {
                    self.key(self.a): 50,
                    self.key(self.b): 50,
                }
                self.assertFalse(line.pan_over_budget)
                line.product_qty = 3
                self.assertTrue(line.pan_over_budget)
        order.button_confirm()
        order.date_approve = "2024-03-01"
        self.assertEqual(self.amounts(budget)[0], (100, 700.02))
        order.invalidate_recordset()
        order.order_line.invalidate_recordset()
        self.assertTrue(order.order_line.pan_over_budget)
        other = self.order(1, {self.key(self.b): 100})
        self.assertFalse(other.order_line.pan_over_budget)
        budget.action_budget_draft()
        order.order_line.invalidate_recordset()
        self.assertFalse(order.order_line.pan_over_budget)
        late = self.order(9999, {self.key(self.b): 100}, day="2025-03-01")
        self.assertFalse(late.order_line.pan_over_budget)

    def test_two_lines_of_one_order(self):
        """Neither is too much, together they are."""
        self.budget([({self.col_p: self.a.id}, 150)])
        order = self.order(100, {self.key(self.a): 100}, confirm=False)
        self.assertFalse(order.order_line.pan_over_budget)
        order.order_line.copy({"order_id": order.id})
        order.order_line.invalidate_recordset()
        self.assertEqual(order.order_line.mapped("pan_over_budget"), [True, True])

    def test_smart_button(self):
        budget = self.budget(
            [({self.col_p: self.a.id}, 500), ({self.col_p: self.b.id}, 5000)]
        )
        order = self.order(400, {self.key(self.a): 100})
        self.assertTrue(order.pan_has_budget)
        action = order.action_pan_budget()
        rows = self.env[action["res_model"]].search(action["domain"])
        self.assertEqual(rows.budget_line_id, budget.crossovered_budget_line_ids[0])
        self.assertEqual(sum(rows.mapped("committed")), 400)
        source = rows.filtered(lambda row: row.source == "ordered")
        self.assertEqual(source.action_open_source()["res_id"], order.id)
        self.assertFalse(self.order(400, False).pan_has_budget)

    def test_buyer(self):
        """Somebody of purchasing, without a right on the books, sees the red line."""
        self.budget([({self.col_p: self.a.id}, 10)])
        order = self.order(400, {self.key(self.a): 100}, confirm=False)
        buyer = new_test_user(
            self.env,
            login="pan_buyer",
            groups="purchase.group_purchase_user",
            company_id=self.company.id,
            company_ids=[Command.set(self.company.ids)],
        )
        self.assertTrue(buyer.has_group("analytic.group_analytic_accounting"))
        self.env.invalidate_all()
        line = order.with_user(buyer).order_line
        self.assertTrue(line.pan_over_budget)
        order.with_user(buyer).button_confirm()
        with Form(order.with_user(buyer)) as form:
            form.partner_ref = "x"

    def test_branch(self):
        branch = self.env["res.company"].create(
            {"name": "Branch", "parent_id": self.company.id}
        )
        self.env.user.company_ids |= branch
        self.env = self.env(
            context={"allowed_company_ids": (self.company | branch).ids}
        )
        budgets = [
            self.budget([({self.col_p: self.a.id}, 50)], company_id=company.id)
            for company in (self.company, branch)
        ]
        order = self.env["purchase.order"].create(
            {
                "partner_id": self.partner_a.id,
                "company_id": branch.id,
                "order_line": [
                    Command.create(
                        {
                            "product_id": self.product_a.id,
                            "price_unit": 60,
                            "tax_ids": [],
                            "analytic_distribution": {self.key(self.a): 100},
                        }
                    )
                ],
            }
        )
        order.button_confirm()
        order.date_approve = "2024-03-01"
        self.assertEqual([self.amounts(b) for b in budgets], [[(0, 60)], [(0, 60)]])

    def test_order_at_midnight(self):
        """31 December 23:30 in London is January in Amsterdam."""
        self.company.partner_id.tz = "Europe/Amsterdam"
        budget = self.budget([({self.col_p: self.a.id}, 50)])
        order = self.order(60, {self.key(self.a): 100}, day="2024-12-31")
        self.assertEqual(self.amounts(budget), [(0, 60)])
        order.date_approve = "2024-12-31 23:30:00"
        self.assertEqual(self.amounts(budget), [(0, 0)])
        order.order_line.invalidate_recordset()
        self.assertFalse(order.order_line.pan_over_budget)

    def test_orders_of_before(self):
        budget = self.budget([({self.col_p: self.a.id}, 500)])
        open_, done = (self.order(400, {self.key(self.a): 100}) for _ in range(2))
        self.bill(done, 1)
        lines = (open_ | done).order_line
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE purchase_order_line SET pan_budget_cost = NULL,"
            " pan_budget_account_id = NULL WHERE id = ANY(%s)",
            [lines.ids],
        )
        self.env.invalidate_all()
        hooks.post_init_hook(self.env)
        self.assertEqual(open_.order_line.pan_budget_cost, 400)
        self.assertEqual(self.amounts(budget), [(400, 800)])
        # A bill of before that is taken back: its order counts again.
        done.invoice_ids.button_draft()
        self.assertEqual(self.amounts(budget), [(0, 800)])
