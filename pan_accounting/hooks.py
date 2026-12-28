# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import Command, fields


def post_init_hook(env):
    companies = env["res.company"].search([])
    companies._pan_set_follow_up()
    env["account.chart.template"]._pan_set_bank_fees_account(companies)
    env["account.journal"].search([("type", "=", "bank")])._pan_add_sepa_transfer()
    _post_depreciation_by_itself(env)


def _post_depreciation_by_itself(env):
    """Depreciation is posted when its date has come. The OCA ships this job switched off.
    It stays off in books that have depreciation waiting from before: the first night would
    book all of it. Post Depreciation in the menu does that when the bookkeeper wants it."""
    cron = env.ref(
        "account_asset_management.ir_cron_assets_generator", raise_if_not_found=False
    )
    waiting = env["account.asset.line"].search_count(
        [
            ("type", "=", "depreciate"),
            ("init_entry", "=", False),
            ("move_check", "=", False),
            ("line_date", "<", fields.Date.today()),
        ],
        limit=1,
    )
    if cron and not waiting:
        cron.active = True


def uninstall_hook(env):
    """Community's own groups and menu get their names and links back."""

    def ref(xmlid):
        return env.ref(xmlid, raise_if_not_found=False)

    user, readonly = (
        ref("account.group_account_user"),
        ref("account.group_account_readonly"),
    )
    manager, menu = ref("account.group_account_manager"), ref("account.menu_finance")
    if manager and user:
        manager.implied_ids = [Command.unlink(user.id)]
    if user:
        user.write({"name": "Show Full Accounting Features", "privilege_id": False})
    if readonly:
        readonly.write(
            {"name": "Show Accounting Features - Readonly", "privilege_id": False}
        )
    if menu:
        menu.name = "Invoicing"
        menu._pan_accounting_name_back()
        menu._pan_accounting_icon_back()
    env["res.company"]._pan_menus_back()
