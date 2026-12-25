# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """An upgrade does not install a new module by itself, also not with auto_install"""
    env = api.Environment(cr, SUPERUSER_ID, {})
    modules = env["ir.module.module"]
    if "point_of_sale" in modules._installed():
        modules.search(
            [("name", "=", "pan_l10n_nl_books_pos"), ("state", "=", "uninstalled")]
        ).button_install()
