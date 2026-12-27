# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).


def post_init_hook(env):
    env["account.journal"].search([("type", "=", "bank")])._pan_add_direct_debit()
    # Collected before this module was there
    env["account.banking.mandate"].search(
        [("last_debit_date", "!=", False)]
    ).pan_collected = True


def uninstall_hook(env):
    env["res.company"]._pan_direct_debit_menus_back()
