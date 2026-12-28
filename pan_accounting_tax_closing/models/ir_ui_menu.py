# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, models
from odoo.fields import Domain
from odoo.http import request


class IrUiMenu(models.Model):
    _inherit = "ir.ui.menu"

    def load_web_menus(self, debug):
        """Tax Closings is for a company without a return of its own country, and for
        whoever has closings from before that return came. Not in the blacklist: that is
        kept per user, whatever companies are selected."""
        menus = super().load_web_menus(debug)
        menu = self.env.ref(
            "pan_accounting_tax_closing.menu_pan_tax_closing", raise_if_not_found=False
        )
        if menu and menu.id in menus and not self._pan_shows_tax_closings():
            del menus[menu.id]
            for other in menus.values():
                if menu.id in other["children"]:
                    other["children"] = [c for c in other["children"] if c != menu.id]
        return menus

    @api.model
    def _pan_shows_tax_closings(self):
        companies = self._pan_selected_companies()
        Closing = self.env["pan.tax.closing"].sudo()
        return any(company._pan_closing_countries() for company in companies) or bool(
            Closing.search_count(
                Closing._pan_by_hand() & Domain("company_id", "in", companies.ids),
                limit=1,
            )
        )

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
