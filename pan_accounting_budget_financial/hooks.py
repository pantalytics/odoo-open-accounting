# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).


def post_init_hook(env):
    """Budgets that were made with OCA's own screens get their lines."""
    env["mis.budget.by.account.item"].with_context(active_test=False).search(
        [("pan_line_id", "=", False)]
    )._pan_find_lines()


def uninstall_hook(env):
    env["res.company"]._pan_financial_budget_menu(ours=False)
