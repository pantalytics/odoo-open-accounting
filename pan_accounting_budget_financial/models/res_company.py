# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, models

THEIRS = (
    "mis_builder_budget.mis_budget_menu",
    "mis_builder_budget.mis_budget_by_account_menu",
)
EVERYBODY = (
    "mis_builder_budget.mis_budget_by_account_access_base_user",
    "mis_builder_budget.mis_budget_by_account_item_access_base_user",
)
OURS = "pan_accounting_budget_financial.menu_financial_budget"


class ResCompany(models.Model):
    _inherit = "res.company"

    @api.model
    def _pan_financial_budget_menu(self, ours=True):
        """One menu for one thing: OCA's two sleep until we go. The same for its rule that
        every employee may read what the company plans to earn."""
        for xmlid in THEIRS + EVERYBODY:
            if record := self.env.ref(xmlid, raise_if_not_found=False):
                record.active = not ours

    @api.model
    def _pan_menus_back(self):
        """The menu Management goes with pan_accounting; ours does not stay under it."""
        super()._pan_menus_back()
        menu = self.env.ref(OURS, raise_if_not_found=False)
        above = self.env.ref("account.menu_finance_entries", raise_if_not_found=False)
        if menu and above:
            menu.parent_id = above
