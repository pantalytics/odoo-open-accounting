# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from collections import defaultdict

from odoo import api, fields, models

from odoo.addons.pan_accounting_budget_analytic.models.crossovered_budget import (
    OPEN_STATES,
)


class CrossoveredBudgetLines(models.Model):
    _inherit = "crossovered.budget.lines"

    def _pan_committed_without(self, order):
        self.ensure_one()
        rows = self.env["pan.budget.report"]._read_group(
            [
                ("budget_line_id", "=", self.id),
                "|",
                ("res_model", "!=", "purchase.order"),
                ("res_id", "!=", order._origin.id),
            ],
            aggregates=["committed:sum"],
        )
        return rows[0][0] or 0.0


class PurchaseOrder(models.Model):
    _inherit = "purchase.order"

    pan_has_budget = fields.Boolean(
        compute="_compute_pan_has_budget", compute_sudo=True
    )

    @api.depends("order_line.analytic_distribution")
    def _compute_pan_has_budget(self):
        for order in self:
            order.pan_has_budget = any(order.order_line.mapped("analytic_distribution"))

    def _pan_budget_date(self):
        """The day it was confirmed, in the time zone the report uses. A quotation: the day
        it is to be ordered."""
        self.ensure_one()
        day = self.date_approve if self.state == "purchase" else self.date_order
        zone = self.company_id.partner_id.tz or "UTC"
        return fields.Datetime.context_timestamp(
            self.with_context(tz=zone), day or fields.Datetime.now()
        ).date()

    def _pan_budget_lines(self):
        """The lines of open budgets for costs, each with the lines of this order that are
        for it."""
        self.ensure_one()
        found = defaultdict(lambda: self.env["purchase.order.line"])
        if self.state == "cancel" or not self.company_id:
            return found
        day = self._pan_budget_date()
        order_lines = self.order_line.filtered(lambda line: not line.display_type)
        accounts = {
            int(part)
            for line in order_lines
            for key in line.analytic_distribution or {}
            for part in key.split(",")
        }
        budget_lines = (
            self.env["crossovered.budget.lines"]
            .sudo()
            .search(
                [
                    ("crossovered_budget_id.state", "in", OPEN_STATES),
                    ("crossovered_budget_id.budget_type", "!=", "revenue"),
                    ("company_id", "parent_of", self.company_id.id),
                    ("date_from", "<=", day),
                    ("date_to", ">=", day),
                    ("analytic_account_id", "in", [*accounts, False]),
                ]
            )
        )
        for budget_line in budget_lines:
            for line in order_lines:
                if line._pan_budget_share(budget_line) is not None:
                    found[budget_line] |= line
        return found

    def _pan_budget_amount(self, budget_line, order_lines):
        """What this order adds to Committed, with the sign of the budget."""
        currency = budget_line.currency_id
        amount = sum(
            currency.round(
                line.pan_budget_cost
                * line._pan_unbilled()
                * line._pan_budget_share(budget_line)
            )
            for line in order_lines
        )
        return amount if budget_line.budget_type == "expense" else -amount

    def action_pan_budget(self):
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id(
            "pan_accounting_budget_analytic.pan_budget_report_action"
        )
        lines = self.env["crossovered.budget.lines"].browse()
        for budget_line in self._pan_budget_lines():
            lines |= budget_line
        action["domain"] = [("budget_line_id", "in", lines.ids)]
        action["context"] = {}
        return action
