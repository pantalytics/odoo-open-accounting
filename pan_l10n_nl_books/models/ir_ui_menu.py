# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, models
from odoo.fields import Domain
from odoo.http import request

VAT_RETURN = "pan_l10n_nl_books.menu_dutch_vat_return"
AUDIT_FILE = "pan_l10n_nl_books.menu_dutch_audit_file"
# The OCA's menu, and ours for the same screen
TWICE = {
    "l10n_nl_tax_statement.menu_account_vat_statement_nl": VAT_RETURN,
    "l10n_nl_xaf_auditfile_export.menu_auditfiles": AUDIT_FILE,
}


class IrUiMenu(models.Model):
    _inherit = "ir.ui.menu"

    def _load_menus_blacklist(self):
        """One menu per screen. Did somebody delete or archive ours, then OCA's shows."""
        hidden = super()._load_menus_blacklist()
        for theirs, ours in TWICE.items():
            menu = self.env.ref(ours, raise_if_not_found=False)
            other = self.env.ref(theirs, raise_if_not_found=False)
            if menu and other and menu.sudo().active and menu.parent_id.sudo().active:
                hidden.append(other.id)
        return hidden

    @api.model
    def _pan_dutch_menus(self, companies):
        """{menu: (records these companies may still have, its name with the country)}. The
        name is None for what is Dutch by its name already."""
        own = Domain("company_id", "in", companies.ids)
        returns = self.env["l10n.nl.vat.statement"], own
        files = self.env["xaf.auditfile.export"], own
        return {
            VAT_RETURN: (returns, self.env._("VAT returns and ICP (NL)")),
            AUDIT_FILE: (files, None),
            "l10n_nl_tax_statement.menu_account_vat_statement_nl": (returns, None),
            "l10n_nl_xaf_auditfile_export.menu_auditfiles": (files, None),
        }

    def load_web_menus(self, debug):
        """What is Dutch is for a company that files there, and for whoever has records of
        it. Not in the blacklist: that is kept per user, whatever companies are selected."""
        menus = super().load_web_menus(debug)
        companies = self._pan_selected_companies()
        here = [company._pan_files_btw() for company in companies]
        for name, (found, abroad) in self._pan_dutch_menus(companies).items():
            menu = self.env.ref(name, raise_if_not_found=False)
            if not menu or menu.id not in menus:
                continue
            model, domain = found
            records = model.sudo().with_context(active_test=False)
            if not any(here) and not records.search_count(domain, limit=1):
                self._pan_drop_menu(menus, menu.id)
            elif abroad and not all(here):
                menus[menu.id]["name"] = abroad
        return menus

    @api.model
    def _pan_drop_menu(self, menus, menu_id):
        """And the heading above it, when nothing else is in there"""
        del menus[menu_id]
        for number, other in list(menus.items()):
            if menu_id in other["children"]:
                other["children"] = [c for c in other["children"] if c != menu_id]
                if number != "root" and not (other["children"] or other["actionID"]):
                    self._pan_drop_menu(menus, number)

    @api.model
    def _pan_selected_companies(self):
        """The web client asks for its menus without a context: the selected companies are
        in its cookie. A page load follows on every other choice."""
        companies = self.env.companies
        if request and "allowed_company_ids" not in self.env.context:
            chosen = (request.cookies.get("cids") or "").split("-")
            ids = [int(number) for number in chosen if number.isdigit()]
            companies = companies.filtered(lambda c: c.id in ids) or companies
        return companies
