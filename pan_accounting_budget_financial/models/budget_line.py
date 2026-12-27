# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, fields, models
from odoo.tools.misc import format_date

from .budget import MOST_MONTHS, months_between

MONTHS = [f"month_{number}" for number in range(1, MOST_MONTHS + 1)]


class FinancialBudgetLine(models.Model):
    """An account in a budget. Its amounts are in the items, one per month."""

    _name = "pan.financial.budget.line"
    _description = "Financial Budget Line"
    _order = "budget_id, account_id"
    _rec_name = "account_id"
    _check_company_auto = True

    budget_id = fields.Many2one(
        "mis.budget.by.account", string="Budget", required=True, ondelete="cascade"
    )
    state = fields.Selection(related="budget_id.state")
    company_id = fields.Many2one(related="budget_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    account_id = fields.Many2one(
        "account.account",
        string="Account",
        required=True,
        check_company=True,
        index=True,
        domain="[('account_type', '!=', 'off_balance')]",
    )
    item_ids = fields.One2many(
        "mis.budget.by.account.item", "pan_line_id", string="Months"
    )
    amount = fields.Monetary(
        string="Budgeted", compute="_compute_amounts", readonly=False
    )
    # One column per month. The view gives them the names of the months.
    for _number, _name_of in enumerate(MONTHS, 1):
        locals()[_name_of] = fields.Monetary(
            string=f"Month {_number}",
            compute="_compute_amounts",
            readonly=False,
        )
    del _number, _name_of

    _account_once = models.Constraint(
        "UNIQUE(budget_id, account_id)",
        "This account is in the budget already.",
    )

    @api.depends(
        "item_ids.balance",
        "item_ids.date_from",
        "item_ids.date_to",
        "account_id",
        "budget_id.date_from",
        "budget_id.date_to",
    )
    def _compute_amounts(self):
        for line in self:
            sign = line.account_id._pan_budget_sign() if line.account_id else 1
            line.amount = sum(line.item_ids.mapped("balance")) * sign
            amounts = line._pan_month_amounts()
            for number, name in enumerate(MONTHS):
                line[name] = amounts[number] if number < len(amounts) else 0

    def _pan_month_amounts(self):
        """An item of another period than a month counts by its days."""
        self.ensure_one()
        months = self.budget_id._pan_months()
        amounts = [0] * len(months)
        if not self.item_ids:
            return amounts
        sign = self.account_id._pan_budget_sign()
        place = {month: number for number, month in enumerate(months)}
        apart = False
        for item in self.item_ids:
            if (number := place.get((item.date_from, item.date_to))) is not None:
                amounts[number] += item.balance * sign
                continue
            apart = True
            for number, (start, end) in enumerate(months):
                days, of = item._intersect_days(
                    item.date_from, item.date_to, start, end
                )
                amounts[number] += item.balance * sign * max(days, 0) / of
        return self.budget_id._pan_round(amounts) if apart else amounts

    def _pan_set_months(self, amounts, everything=False):
        """Give months (by their number, from 0) their amount."""
        self.ensure_one()
        self.budget_id._pan_check_draft()
        # Of two people who change one account, the second waits and reads again.
        self.env.cr.execute(
            "UPDATE pan_financial_budget_line SET write_date = write_date WHERE id = %s",
            [self.id],
        )
        months = self.budget_id._pan_months()
        items = {(item.date_from, item.date_to): item for item in self.item_ids}
        if len(items) < len(self.item_ids) or items.keys() - set(months):
            if not everything:
                amounts = {**dict(enumerate(self._pan_month_amounts())), **amounts}
            self.item_ids.unlink()
            items = {}
        sign = self.account_id._pan_budget_sign()
        new = []
        for number, amount in amounts.items():
            if number >= len(months):
                continue
            balance = self.currency_id.round(amount) * sign
            if item := items.get(months[number]):
                if balance != item.balance:
                    item.with_context(pan_months=True).balance = balance
            elif balance:
                new.append(
                    {
                        "pan_line_id": self.id,
                        "budget_id": self.budget_id.id,
                        "account_id": self.account_id.id,
                        "company_id": self.company_id.id,
                        "date_from": months[number][0],
                        "date_to": months[number][1],
                        "debit": max(balance, 0),
                        "credit": max(-balance, 0),
                    }
                )
        self.env["mis.budget.by.account.item"].with_context(pan_months=True).create(new)

    def _pan_take_amounts(self, vals):
        """The amounts out of vals, as {number of the month: amount}, or as one amount for
        the whole budget. What is typed per month goes before."""
        months = {
            number: vals.pop(name) for number, name in enumerate(MONTHS) if name in vals
        }
        amount = vals.pop("amount", None)
        return months, amount

    def _pan_give_amounts(self, months, amount):
        for line in self:
            if not months and amount is not None:
                line._pan_set_months(
                    dict(enumerate(line.budget_id._pan_spread(amount)))
                )
            elif months:
                line._pan_set_months(months)

    @api.onchange("amount")
    def _onchange_amount(self):
        if self.budget_id and self.amount != sum(self[name] for name in MONTHS):
            amounts = self.budget_id._pan_spread(self.amount)
            for number, amount in enumerate(amounts[:MOST_MONTHS]):
                self[MONTHS[number]] = amount

    @api.onchange(*MONTHS)
    def _onchange_months(self):
        self.amount = sum(self[name] for name in MONTHS)

    @api.model_create_multi
    def create(self, vals_list):
        vals_list = [dict(vals) for vals in vals_list]
        typed = [self._pan_take_amounts(vals) for vals in vals_list]
        lines = super().create(vals_list)
        if not self.env.context.get("pan_find_lines"):
            lines.budget_id._pan_check_draft()
        for line, (months, amount) in zip(lines, typed):
            # A new row of a list brings a zero for every month.
            months = {number: value for number, value in months.items() if value}
            line._pan_give_amounts(months, amount)
        return lines

    def write(self, vals):
        self.budget_id._pan_check_draft()
        vals = dict(vals)
        typed = self._pan_take_amounts(vals)
        before = (
            {line: line._pan_month_amounts() for line in self}
            if "account_id" in vals
            else {}
        )
        res = super().write(vals) if vals else True
        for line, amounts in before.items():
            line.item_ids.with_context(pan_months=True).account_id = line.account_id
            # A cost that becomes revenue is on the other side of the ledger.
            line._pan_set_months(dict(enumerate(amounts)))
        self._pan_give_amounts(*typed)
        return res

    @api.ondelete(at_uninstall=False)
    def _pan_unlink_draft(self):
        self.budget_id._pan_check_draft()

    def copy_data(self, default=None):
        return [
            {**vals, **dict(zip(MONTHS, line._pan_month_amounts()))}
            for line, vals in zip(self, super().copy_data(default))
        ]

    @api.model
    def _get_view_cache_key(self, view_id=None, view_type="form", **options):
        key = super()._get_view_cache_key(view_id, view_type, **options)
        return key + (self.env.context.get("pan_period_view_ref"),)

    @api.model
    def _get_view(self, view_id=None, view_type="form", **options):
        arch, view = super()._get_view(view_id, view_type, **options)
        period = self.env.context.get("pan_period_view_ref")
        if view_type == "list" and period:
            start, end = map(fields.Date.to_date, period.split("/"))
            months = months_between(start, end)[:MOST_MONTHS]
            for number, name in enumerate(MONTHS):
                for node in arch.xpath(f"//field[@name='{name}']"):
                    if number < len(months):
                        label = format_date(
                            self.env, months[number][0], date_format="MMM yyyy"
                        )
                        node.set("string", label)
                        node.set("column_invisible", "0")
        return arch, view
