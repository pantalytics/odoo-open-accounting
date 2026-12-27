# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from calendar import monthrange
from datetime import date, timedelta
from fractions import Fraction

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

MOST_MONTHS = 24


def months_between(start, end):
    """The calendar months of a period; the first and the last can be a part of one."""
    months = []
    while start <= end:
        last = date(start.year, start.month, monthrange(start.year, start.month)[1])
        months.append((start, min(last, end)))
        start = last + timedelta(days=1)
    return months


class FinancialBudget(models.Model):
    _inherit = "mis.budget.by.account"
    _description = "Financial Budget"
    _order = "date_from desc, name, id desc"

    name = fields.Char(string="Budget Name")
    date_from = fields.Date(
        string="Start Date", default=lambda self: self._pan_default_year()["date_from"]
    )
    date_to = fields.Date(
        string="End Date", default=lambda self: self._pan_default_year()["date_to"]
    )
    state = fields.Selection(
        string="Status",
        selection_add=[("draft",), ("confirmed", "Open"), ("cancelled",)],
        ondelete={"confirmed": "set default"},
    )
    company_id = fields.Many2one(required=True)
    # They are copied with the lines.
    item_ids = fields.One2many(copy=False)
    pan_line_ids = fields.One2many(
        "pan.financial.budget.line", "budget_id", string="Budget Lines", copy=True
    )
    pan_currency_id = fields.Many2one(related="company_id.currency_id")
    pan_profit = fields.Monetary(
        string="Net Profit",
        compute="_compute_pan_profit",
        currency_field="pan_currency_id",
    )

    @api.model
    def _pan_default_year(self):
        return self.env.company._pan_fiscal_year(fields.Date.context_today(self))

    @api.depends("item_ids.balance", "item_ids.account_id")
    def _compute_pan_profit(self):
        for budget in self:
            budget.pan_profit = -sum(
                budget.item_ids.filtered(
                    lambda i: i.account_id.internal_group in ("income", "expense")
                ).mapped("balance")
            )

    @api.constrains("date_from", "date_to")
    def _pan_check_period(self):
        for budget in self:
            if budget.date_from > budget.date_to:
                raise ValidationError(
                    self.env._("The start date is after the end date.")
                )
            if len(budget._pan_months()) > MOST_MONTHS:
                raise ValidationError(
                    self.env._("A budget has %s months at most.", MOST_MONTHS)
                )

    def _pan_months(self):
        self.ensure_one()
        if not (self.date_from and self.date_to):
            return []
        return months_between(self.date_from, self.date_to)

    def _pan_spread(self, amount):
        """An amount over the months: the same for each, less for a part of a month. What
        is lost in rounding goes to the next month, so together they are the amount."""
        months = self._pan_months()
        weights = [
            Fraction((end - start).days + 1, monthrange(end.year, end.month)[1])
            for start, end in months
        ]
        amount = Fraction(str(self.company_id.currency_id.round(amount)))
        total = sum(weights)
        return self._pan_round([amount * weight / total for weight in weights])

    def _pan_round(self, amounts):
        """Round each so that their sum is the sum, rounded."""
        rounding = self.company_id.currency_id.round
        exact, done, result = Fraction(0), 0.0, []
        for amount in amounts:
            exact += Fraction(amount)
            result.append(rounding(rounding(float(exact)) - done))
            done = rounding(done + result[-1])
        return result

    def _pan_check_draft(self):
        if any(budget.state != "draft" for budget in self):
            raise UserError(
                self.env._("Only a budget in draft can be changed. Reset it to draft.")
            )

    def write(self, vals):
        if {"date_from", "date_to", "company_id"} & vals.keys():
            changed = self.filtered(
                lambda b: any(
                    name in vals
                    and b[name]
                    != b._fields[name].convert_to_record(
                        b._fields[name].convert_to_cache(vals[name], b), b
                    )
                    for name in ("date_from", "date_to", "company_id")
                )
            )
            changed._pan_check_draft()
            if "company_id" in vals and changed.pan_line_ids.filtered(
                lambda line: line.company_id.id != vals["company_id"]
            ):
                raise UserError(
                    self.env._(
                        "Delete the budget lines before you choose another company."
                    )
                )
            if changed.pan_line_ids:
                return self._pan_move_period(vals)
        return super().write(vals)

    def _pan_move_period(self, vals):
        """To as many months: each month keeps its amount, as in a copy for next year. To
        more or fewer: the amount of the whole budget is spread again."""
        vals = dict(vals)
        lines = vals.pop("pan_line_ids", None)
        before = {
            line: (line.amount, line._pan_month_amounts()) for line in self.pan_line_ids
        }
        res = super().write(vals)
        for line, (amount, amounts) in before.items():
            if len(amounts) != len(line.budget_id._pan_months()):
                amounts = line.budget_id._pan_spread(amount)
            line._pan_set_months(dict(enumerate(amounts)), everything=True)
        if lines:
            super().write({"pan_line_ids": lines})
        return res

    @api.ondelete(at_uninstall=False)
    def _pan_unlink_draft(self):
        if any(budget.state == "confirmed" for budget in self):
            raise UserError(
                self.env._("Only a budget in draft or a cancelled one can be deleted.")
            )

    def action_pan_months(self):
        """The amounts per month, with the months of this budget above the columns."""
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id(
            "pan_accounting_budget_financial.financial_budget_month_action"
        )
        draft = self.state == "draft" and self.has_access("write")
        action.update(
            display_name=self.name,
            domain=[("budget_id", "=", self.id)],
            context={
                "default_budget_id": self.id,
                "create": draft,
                "edit": draft,
                "delete": draft,
                # The browser passes on what ends like this, and remembers the view by it.
                "pan_period_view_ref": f"{self.date_from}/{self.date_to}",
            },
        )
        return action

    def _pan_window(self, xmlid):
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id(
            f"pan_accounting_budget_financial.{xmlid}"
        )
        action["context"] = {
            "default_budget_id": self.id,
            "default_budget_ids": self.ids,
        }
        return action

    def action_pan_copy_actuals(self):
        return self._pan_window("financial_budget_copy_action")

    def action_pan_import(self):
        return self._pan_window("financial_budget_import_action")

    def action_pan_compare(self):
        return self._pan_window("financial_budget_compare_action")

    def action_pan_export(self):
        self.ensure_one()
        window = self.env["pan.financial.budget.import"].create({"budget_id": self.id})
        return {
            "type": "ir.actions.act_url",
            "url": f"/web/content/{window._name}/{window.id}/current/"
            f"{window.current_name}?download=true",
            "target": "download",
        }
