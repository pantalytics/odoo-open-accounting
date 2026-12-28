# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import models


class ResCompany(models.Model):
    _inherit = "res.company"

    def _pan_menus_back(self):
        """The menu Management goes with pan_accounting; ours does not stay under it."""
        super()._pan_menus_back()
        menu = self.env.ref(
            "pan_accounting_transfer.menu_pan_transfer", raise_if_not_found=False
        )
        above = self.env.ref("account.menu_finance_entries", raise_if_not_found=False)
        if menu and above:
            menu.parent_id = above
