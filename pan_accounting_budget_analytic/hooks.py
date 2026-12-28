# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import Command
from odoo.tools import SQL

from odoo.addons.base.models.ir_model import MODULE_UNINSTALL_FLAG

LINES = "crossovered.budget.lines"


def post_init_hook(env):
    plans = env["account.analytic.plan"].search([])
    for model in (LINES, "pan.budget.report"):
        plans._sync_plan_column(model)
    # Budgets of before have one analytic account: give it its place among the plans. Not
    # through write(), because lines of an open budget are locked.
    env.flush_all()
    accounts = env[LINES].search([]).analytic_account_id
    for plan, of_plan in accounts.grouped("plan_id").items():
        env.cr.execute(
            SQL(
                "UPDATE crossovered_budget_lines SET %s = analytic_account_id"
                " WHERE analytic_account_id = ANY(%s)",
                SQL.identifier(plan._column_name()),
                of_plan.ids,
            )
        )
    env[LINES].invalidate_model()
    give_analytic_accounts(env, "account.group_account_invoice")
    give_analytic_accounts(env, "account.group_account_readonly")


def give_analytic_accounts(env, group):
    """A budget per analytic account needs analytic accounts. The setting of Odoo gives them
    to every employee, and with them the hours of all colleagues, to read and to change."""
    env.ref(group).implied_ids = [
        Command.link(env.ref("analytic.group_analytic_accounting").id)
    ]


def uninstall_hook(env):
    """The columns of the plans are fields of the database, not of this module."""
    env["ir.model.fields"].search(
        [
            ("model", "=", LINES),
            ("state", "=", "manual"),
            ("relation", "in", ["account.analytic.account", "account.analytic.plan"]),
            ("name", "=like", "x\\_%"),
        ]
    ).with_context(**{MODULE_UNINSTALL_FLAG: True}).unlink()
    env["res.company"]._pan_budget_menu(ours=False)
