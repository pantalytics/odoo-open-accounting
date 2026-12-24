# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import models

# The OCA's menu, and ours for the same screen under Netherlands
TWICE = {
    "l10n_nl_tax_statement.menu_account_vat_statement_nl": "menu_dutch_vat_return",
    "l10n_nl_xaf_auditfile_export.menu_auditfiles": "menu_dutch_audit_file",
}


class IrUiMenu(models.Model):
    _inherit = "ir.ui.menu"

    def _load_menus_blacklist(self):
        """One menu per screen. Did somebody delete or archive ours, then OCA's shows."""
        hidden = super()._load_menus_blacklist()
        for theirs, ours in TWICE.items():
            menu = self.env.ref(f"pan_l10n_nl_books.{ours}", raise_if_not_found=False)
            other = self.env.ref(theirs, raise_if_not_found=False)
            if menu and other and menu.sudo().active and menu.parent_id.sudo().active:
                hidden.append(other.id)
        return hidden
