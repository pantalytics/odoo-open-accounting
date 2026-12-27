# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import float_compare, format_list

FROZEN = {
    "date_from",
    "date_to",
    "paid_date",
    "planned_amount",
    "general_budget_id",
    "analytic_account_id",
    "crossovered_budget_id",
}


class CrossoveredBudgetLines(models.Model):
    _name = "crossovered.budget.lines"
    _inherit = ["crossovered.budget.lines", "analytic.plan.fields.mixin"]
    _check_company_auto = True

    # The first account of the line, for who reads this field. The plans have their own.
    analytic_account_id = fields.Many2one(
        string="First Analytic Account", index="btree_not_null"
    )
    general_budget_id = fields.Many2one(required=False)
    currency_id = fields.Many2one(related="company_id.currency_id")
    budget_type = fields.Selection(related="crossovered_budget_id.budget_type")
    budget_state = fields.Selection(related="crossovered_budget_id.state")
    planned_amount = fields.Float(string="Budgeted")
    practical_amount = fields.Float(string="Achieved", compute_sudo=True)
    committed_amount = fields.Float(
        string="Committed",
        compute="_compute_practical_amount",
        compute_sudo=True,
        digits=0,
        help="What is achieved, and what is ordered and not billed yet.",
    )
    theoretical_amount = fields.Float(string="Theoretical")
    percentage = fields.Float(string="Achieved / Theoretical")
    achieved_percentage = fields.Float(
        string="Achieved %", compute="_compute_pan_percentages", digits=0
    )
    committed_percentage = fields.Float(
        string="Committed %", compute="_compute_pan_percentages", digits=0
    )
    theoretical_percentage = fields.Float(
        string="Theoretical %", compute="_compute_pan_percentages", digits=0
    )
    over_budget = fields.Boolean(compute="_compute_pan_percentages")

    @api.constrains(
        lambda self: [
            *self._get_plan_fnames(),
            "general_budget_id",
            "crossovered_budget_id",
        ]
    )
    def _check_account_id(self):
        """A line on ledger accounts alone, as the OCA has it, is fine."""
        for line in self:
            if not line.general_budget_id and not line._get_analytic_accounts():
                raise ValidationError(
                    self.env._("Choose an analytic account on each budget line.")
                )

    @api.depends("general_budget_id", "crossovered_budget_id", "analytic_account_id")
    def _compute_display_name_budget(self):
        for line in self:
            parts = [
                *line._get_analytic_accounts().mapped("name"),
                line.general_budget_id.name,
            ]
            parts = format_list(self.env, [part for part in parts if part])
            line.display_name = " - ".join(
                part for part in (line.crossovered_budget_id.name, parts) if part
            )

    # The columns of the plans come and go, so they are no dependency: see write.
    @api.depends(
        "analytic_account_id",
        "general_budget_id.account_ids",
        "date_from",
        "date_to",
        "company_id",
        "budget_type",
    )
    def _compute_practical_amount(self):
        """The same rows as in the budget report, so one always explains the other."""
        amounts = {
            line.id: (achieved, committed)
            for line, achieved, committed in self.env["pan.budget.report"]._read_group(
                [("budget_line_id", "in", self._origin.ids)],
                ["budget_line_id"],
                ["achieved:sum", "committed:sum"],
            )
        }
        for line in self:
            achieved, committed = amounts.get(line._origin.id, (0.0, 0.0))
            line.practical_amount = achieved
            line.committed_amount = committed

    @api.depends("paid_date", "date_from", "date_to", "planned_amount")
    def _compute_theoretical_amount(self):
        """The part of the days that is over, today included. OCA counts in seconds: another
        amount at every look, and nothing at all on the first day."""
        paid = self.filtered("paid_date")
        super(CrossoveredBudgetLines, paid)._compute_theoretical_amount()
        today = fields.Date.context_today(self)
        for line in self - paid:
            line.theoretical_amount = 0.0
            if line.date_from and line.date_to and line.date_from <= today:
                days = max((line.date_to - line.date_from).days + 1, 1)
                over = min((today - line.date_from).days + 1, days)
                line.theoretical_amount = line.planned_amount * over / days

    @api.depends(
        "planned_amount", "practical_amount", "committed_amount", "theoretical_amount"
    )
    def _compute_pan_percentages(self):
        for line in self:
            planned = line.planned_amount
            line.achieved_percentage = line.practical_amount / planned if planned else 0
            line.committed_percentage = (
                line.committed_amount / planned if planned else 0
            )
            line.theoretical_percentage = (
                line.theoretical_amount / planned if planned else 0
            )
            line.over_budget = line._pan_over_budget(line.committed_amount)

    def _pan_over_budget(self, committed):
        """More spent than allowed. Revenue is never too much, and of a result nobody can say
        that before its period is over."""
        self.ensure_one()
        digits = self.currency_id.decimal_places or 2
        compare = float_compare(committed, self.planned_amount, precision_digits=digits)
        if self.budget_type == "expense":
            return compare > 0
        return self.budget_type == "both" and self.planned_amount < 0 and compare < 0

    def _pan_sync_accounts(self, vals, lines=None):
        """One analytic account, as before, or an account for each plan: both are right."""
        names = self._get_plan_fnames()
        if not vals.get("analytic_account_id") and "analytic_account_id" not in vals:
            return vals
        if any(vals.get(name) for name in names):
            return {k: v for k, v in vals.items() if k != "analytic_account_id"}
        account = self.env["account.analytic.account"].browse(
            vals["analytic_account_id"] or []
        )
        vals = {**vals}
        for column in (
            lines
            and {
                line.analytic_account_id.plan_id._column_name()
                for line in lines
                if line.analytic_account_id
            }
            or ()
        ):
            vals[column] = False
        if account:
            vals[account.plan_id._column_name()] = account.id
        return vals

    def _pan_first_account(self):
        for line in self:
            first = line._get_analytic_accounts()[:1]
            if line.analytic_account_id != first:
                super(CrossoveredBudgetLines, line).write(
                    {"analytic_account_id": first.id}
                )

    @api.model_create_multi
    def create(self, vals_list):
        budgets = self.env["crossovered.budget"]
        ready = []
        for vals in vals_list:
            budget = budgets.browse(vals.get("crossovered_budget_id"))
            if budget:
                vals = {
                    **vals,
                    "date_from": vals.get("date_from") or budget.date_from,
                    "date_to": vals.get("date_to") or budget.date_to,
                }
            budgets |= budget
            ready.append(self._pan_sync_accounts(vals))
        if not self.env.context.get("pan_new_budget"):
            budgets._pan_check_draft()
        lines = super().create(ready)
        lines._pan_first_account()
        return lines

    def write(self, vals):
        if (FROZEN | set(self._get_plan_fnames())) & vals.keys():
            self.crossovered_budget_id._pan_check_draft()
        res = super().write(self._pan_sync_accounts(vals, self))
        if set(self._get_plan_fnames()) & vals.keys() or "analytic_account_id" in vals:
            self._pan_first_account()
            self.invalidate_recordset(["practical_amount", "committed_amount"])
        return res

    @api.ondelete(at_uninstall=False)
    def _pan_unlink_draft(self):
        if any(
            line.budget_state not in ("draft", "cancel") for line in self
        ) and not self.env.context.get("pan_new_budget"):
            raise UserError(self.crossovered_budget_id._pan_not_draft())

    def action_pan_details(self):
        self.ensure_one()
        action = self.crossovered_budget_id.action_pan_report()
        action["name"] = self.display_name
        action["domain"] = [("budget_line_id", "=", self.id)]
        action["view_mode"] = "list,pivot,graph"
        action["views"] = [(False, "list"), (False, "pivot"), (False, "graph")]
        return action
