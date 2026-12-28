# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, models

THEIRS = "account_budget_oca.menu_act_crossovered_budget_view"
OURS = "pan_accounting_budget_analytic.menu_pan_budget"


class ResCompany(models.Model):
    _inherit = "res.company"

    @api.model
    def _pan_budget_menu(self, ours=True):
        """There are budgets in the ledger as well, so ours are called by their full name:
        one menu for them, OCA's sleeps until we go."""
        if menu := self.env.ref(THEIRS, raise_if_not_found=False):
            menu.active = not ours

    @api.model
    def _pan_menus_back(self):
        """The menu Management goes with pan_accounting; ours does not stay under it."""
        super()._pan_menus_back()
        menu = self.env.ref(OURS, raise_if_not_found=False)
        above = self.env.ref("account.menu_finance_entries", raise_if_not_found=False)
        if menu and above:
            menu.parent_id = above
