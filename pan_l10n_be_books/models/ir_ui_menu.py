# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, models
from odoo.http import request


class IrUiMenu(models.Model):
    _inherit = "ir.ui.menu"

    @api.model
    def _pan_belgian_menus(self):
        """{menu: its name with the country}"""
        return {
            "pan_l10n_be_books.menu_vat_return": self.env._("VAT Returns (BE)"),
            "l10n_be_vat_reports.l10_be_vat_intra": self.env._(
                "Intra-Community Listing (BE)"
            ),
            "l10n_be_vat_reports.partner_vat_list_menu": self.env._(
                "Annual Client Listing (BE)"
            ),
        }

    def load_web_menus(self, debug):
        """The Belgian returns are for a company that files there, and for whoever has
        returns of it. Not in the blacklist: that is kept per user, whatever companies are
        selected."""
        menus = super().load_web_menus(debug)
        companies = self._pan_selected_companies()
        here = any(company._pan_files_be_vat() for company in companies) or bool(
            self.env["pan.l10n.be.vat.return"]
            .sudo()
            .search_count([("company_id", "in", companies.ids)], limit=1)
        )
        countries = {
            company.sudo().root_id.account_fiscal_country_id.code
            for company in companies
        }
        for name, with_country in self._pan_belgian_menus().items():
            menu = self.env.ref(name, raise_if_not_found=False)
            if not menu or menu.id not in menus:
                continue
            if not here:
                self._pan_drop_menu(menus, menu.id)
            elif countries != {"BE"}:
                menus[menu.id]["name"] = with_country
        return menus

    # The Dutch app has these two as well: neither needs the other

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
