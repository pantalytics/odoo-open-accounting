# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
import base64
import hashlib

from odoo import api, models

OURS = "pan_accounting,static/description/icon.png"
THEIRS = "account,static/description/icon.png"
# Records of Odoo that have these two words, translated.
INVOICING = "account.group_account_invoice"
ACCOUNTING = "account.menu_finance_entries"
# The sha256 of every icon.png we shipped, the one of now last.
PICTURES = (
    "939bebec5b0702e8e66f90624b27709b2fe411e50cbd1ec686d3000f26a12ce5",
    "45689f805c39759e228bf7e43441e79148e3a495a20d957909b945df694f8043",
)


class IrUiMenu(models.Model):
    _inherit = "ir.ui.menu"

    @api.model
    def _pan_accounting_icon(self):
        """Our icon in the menu, if the menu is still there. Odoo keeps a copy of the
        picture, so an older one of ours is replaced too. What somebody chose or
        uploaded stays."""
        menu = self.env.ref("account.menu_finance", raise_if_not_found=False)
        if menu and menu._pan_accounting_picture() in ("theirs", "old"):
            menu.web_icon = OURS

    @api.model
    def _pan_accounting_name(self):
        """arrange.py names the menu in English only, and Odoo's own translation of
        Invoicing stayed: Facturatie in Dutch. Odoo has the word for Accounting in every
        language, on the menu below this one. What somebody chose stays."""
        menu = self.env.ref("account.menu_finance", raise_if_not_found=False)
        if menu:
            menu._pan_swap_names(INVOICING, ACCOUNTING)

    def _pan_accounting_name_back(self):
        """Uninstall: Odoo's own name in the other languages too."""
        self._pan_swap_names(ACCOUNTING, INVOICING)

    def _pan_swap_names(self, old, new):
        old = self.env.ref(old, raise_if_not_found=False)
        new = self.env.ref(new, raise_if_not_found=False)
        if not old or not new:
            return
        names = {}
        for lang, _name in self.env["res.lang"].get_installed():
            if lang != "en_US" and (
                self.with_context(lang=lang).name == old.with_context(lang=lang).name
            ):
                names[lang] = new.with_context(lang=lang).name
        if names:
            self.update_field_translations("name", names)

    def _pan_accounting_icon_back(self):
        """Uninstall: the menu is Odoo's own and stays, so its icon comes back."""
        if self._pan_accounting_picture() in ("ours", "old"):
            self.web_icon = THEIRS

    def _pan_accounting_picture(self):
        """Whose picture the menu shows: "theirs", "old" or "ours", else False."""
        stored = base64.b64decode(self.web_icon_data or b"")
        if self.web_icon == THEIRS:
            icon = base64.b64decode(self._compute_web_icon_data(THEIRS) or b"")
            return stored in (b"", icon) and "theirs"
        if self.web_icon == OURS:
            picture = hashlib.sha256(stored).hexdigest()
            if picture in PICTURES:
                return "ours" if picture == PICTURES[-1] else "old"
        return False
