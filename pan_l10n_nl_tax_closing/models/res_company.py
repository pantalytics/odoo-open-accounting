# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import models


class ResCompany(models.Model):
    _inherit = "res.company"

    def _pan_country_returns(self):
        """Here, because without this module the Dutch return closes nothing"""
        menu = "pan_l10n_nl_books.menu_dutch_vat_return"
        return super()._pan_country_returns() | {"NL": ("l10n.nl.vat.statement", menu)}

    def _pan_uses_tax_closing(self):
        """The Dutch return books with a tax closing"""
        found = self._pan_country_return()
        return super()._pan_uses_tax_closing() or bool(
            found and found[0] == "l10n.nl.vat.statement"
        )

    def _pan_tax_rounding_account(self, balance):
        """The Dutch chart brings two accounts for this, on the company and without a
        place on the screen"""
        account = super()._pan_tax_rounding_account(balance)
        kind = "loss" if balance > 0 else "profit"
        name = f"l10n_nl_rounding_difference_{kind}_account_id"
        return account or self.sudo().root_id[name].sudo(False)
