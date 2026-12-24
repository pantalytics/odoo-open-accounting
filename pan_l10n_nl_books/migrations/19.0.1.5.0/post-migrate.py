# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """The menu is the user's after the install, so its new group is added here"""
    env = api.Environment(cr, SUPERUSER_ID, {})
    menu = env.ref("pan_l10n_nl_books.menu_dutch_bookkeeping", raise_if_not_found=False)
    if menu and menu.group_ids == env.ref("account.group_account_manager"):
        menu.group_ids |= env.ref("account.group_account_user")
