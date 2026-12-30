# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from datetime import date

from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import new_test_user, tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


@tagged("post_install", "-at_install")
class TestBudget(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        cls.expense = cls.company_data["default_account_expense"]
        plan = cls.env["account.analytic.plan"].create({"name": "Second plan"})
        cls.shop = cls.env["account.analytic.account"].create(
            {"name": "Shop", "plan_id": plan.id, "company_id": cls.company.id}
        )
        post = cls.env["account.budget.post"].create(
            {
                "name": "Costs",
                "company_id": cls.company.id,
                "account_ids": [Command.set(cls.expense.ids)],
            }
        )
        cls.budget = cls.env["crossovered.budget"].create(
            {
                "name": "2024",
                "date_from": date(2024, 1, 1),
                "date_to": date(2024, 12, 31),
                "company_id": cls.company.id,
                "crossovered_budget_line_ids": [
                    Command.create(
                        {
                            "general_budget_id": post.id,
                            "analytic_account_id": analytic,
                            "date_from": date(2024, 1, 1),
                            "date_to": date(2024, 12, 31),
                            "planned_amount": -1000.0,
                        }
                    )
                    for analytic in (False, cls.shop.id)
                ],
            }
        )

    def bill(self, amount, post=True):
        bill = self.init_invoice(
            "in_invoice",
            invoice_date=date(2024, 3, 1),
            amounts=[amount],
            company=self.company,
        )
        bill.invoice_line_ids.write(
            {
                "account_id": self.expense.id,
                "analytic_distribution": {str(self.shop.id): 100},
            }
        )
        if post:
            bill.action_post()
        return bill

    def test_what_is_booked(self):
        """In any analytic plan, and only what is posted."""
        self.bill(300.0)
        self.bill(55.0, post=False)
        lines = self.budget.crossovered_budget_line_ids
        self.assertEqual(lines.mapped("practical_amount"), [-300.0, -300.0])
        for line in lines:
            action = line.action_open_budget_entries()
            items = self.env[action["res_model"]].search(action["domain"])
            field = "amount" if line.analytic_account_id else "balance"
            self.assertEqual(abs(sum(items.mapped(field))), 300.0)

    def test_not_for_every_employee(self):
        employee = new_test_user(self.env, login="pan_employee")
        line = self.budget.crossovered_budget_line_ids[0].with_user(employee)
        with self.assertRaises(AccessError):
            line.read(["planned_amount"])
        with self.assertRaises(AccessError):
            line.write({"planned_amount": 0})
