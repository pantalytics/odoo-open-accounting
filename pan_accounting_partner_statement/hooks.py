# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import Command

STATEMENTS = ("outstanding", "activity", "detailed_activity")


def _actions(env):
    for name in STATEMENTS:
        action = env.ref(
            f"partner_statement.{name}_statement_wizard_action",
            raise_if_not_found=False,
        )
        if action:
            yield action


def post_init_hook(env):
    """The statements are behind two settings that are off. On for whoever makes or reads
    invoices; the settings of OCA switch them off again."""
    for name in ("account.group_account_invoice", "account.group_account_readonly"):
        env.ref(name).implied_ids = [
            Command.link(env.ref(f"partner_statement.group_{kind}_statement").id)
            for kind in ("activity", "outstanding")
        ]
    # The same under Print would be there twice
    for action in _actions(env):
        action.binding_model_id = False


def uninstall_hook(env):
    for action in _actions(env):
        action.binding_model_id = env.ref("base.model_res_partner")
