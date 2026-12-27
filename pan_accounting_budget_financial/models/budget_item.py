# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, fields, models


class FinancialBudgetItem(models.Model):
    """The amount of an account in one month: what MIS Builder reads."""

    _inherit = "mis.budget.by.account.item"
    _description = "Financial Budget Month"

    pan_line_id = fields.Many2one(
        "pan.financial.budget.line", ondelete="cascade", index=True, copy=False
    )
    pan_amount = fields.Monetary(
        string="Budgeted",
        compute="_compute_pan_amount",
        currency_field="company_currency_id",
    )

    @api.depends("balance", "account_id")
    def _compute_pan_amount(self):
        for item in self:
            item.pan_amount = item.balance * item.account_id._pan_budget_sign()

    def _pan_find_lines(self):
        """An item that came another way than through its line: the import, OCA's list."""
        Line = self.env["pan.financial.budget.line"].with_context(pan_find_lines=True)
        for (budget, account), items in self.grouped(
            lambda i: (i.budget_id, i.account_id)
        ).items():
            known = [("budget_id", "=", budget.id), ("account_id", "=", account.id)]
            items.pan_line_id = Line.search(known) or Line.sudo().create(
                {"budget_id": budget.id, "account_id": account.id}
            )

    def _check_dates(self):
        # The items of a line are its months; OCA searches the table for each of them.
        if self.env.context.get("pan_months"):
            return None
        return super()._check_dates()

    @api.model_create_multi
    def create(self, vals_list):
        items = super().create(vals_list)
        items.budget_id._pan_check_draft()
        items.filtered(lambda i: not i.pan_line_id)._pan_find_lines()
        return items

    def write(self, vals):
        if vals.keys() - {"pan_line_id"}:
            self.budget_id._pan_check_draft()
        res = super().write(vals)
        if {"account_id", "budget_id"} & vals.keys():
            self._pan_find_lines()
        return res

    @api.ondelete(at_uninstall=False)
    def _pan_unlink_draft(self):
        self.budget_id._pan_check_draft()


class AccountAccount(models.Model):
    _inherit = "account.account"

    def _pan_budget_sign(self):
        """People type and read revenue, debts and equity as positive amounts."""
        credit = self.internal_group in ("income", "liability", "equity")
        return -1 if credit else 1
