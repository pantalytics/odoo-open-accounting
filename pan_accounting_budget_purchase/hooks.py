# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo.addons.pan_accounting_budget_analytic.hooks import give_analytic_accounts


def pre_init_hook(env):
    """The columns are made here, so the install does not work out the costs of every order
    there ever was."""
    env.cr.execute(
        """
        ALTER TABLE purchase_order_line
            ADD COLUMN IF NOT EXISTS pan_budget_cost numeric,
            ADD COLUMN IF NOT EXISTS pan_budget_account_id integer
        """
    )


def post_init_hook(env):
    give_analytic_accounts(env, "purchase.group_purchase_user")
    lines = env["purchase.order.line"].search(
        [("order_id.state", "!=", "cancel"), ("display_type", "=", False)]
    )
    lines = lines.filtered(
        lambda line: line.state != "purchase" or line.product_qty != line.qty_invoiced
    )
    for name in ("pan_budget_cost", "pan_budget_account_id"):
        env.add_to_compute(lines._fields[name], lines)
    lines.flush_recordset()
