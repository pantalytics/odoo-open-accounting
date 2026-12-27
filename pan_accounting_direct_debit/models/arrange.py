# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""OCA has the three screens apart, between the customer menus and in its own words. Here
they are together under Customers, in the order of the work."""

from odoo import api, models

RECEIVABLES = "account.menu_finance_receivables"
OURS = "pan_accounting_direct_debit.menu_direct_debit"
ORDERS = "account_payment_batch_oca.account_payment_order_inbound_"
MANDATES = "account_payment_mandate.mandate_"
RETURNS = "account_payment_return.payment_return_"

MENUS = (ORDERS + "menu", MANDATES + "menu", RETURNS + "menu")
# Name and sequence, as OCA has them
OCA = (("Debit Orders", 17), ("Banking Mandates", 19), ("Customer Payment Returns", 20))


class ResCompany(models.Model):
    _inherit = "res.company"

    def _pan_menu_names(self):
        return (
            self.env._("Collection Orders"),
            self.env._("Mandates"),
            self.env._("Returned Collections"),
        )

    def _pan_menus_and_actions(self):
        """[(menu, action)], for as far as they are there"""
        return [
            (
                self.env.ref(xmlid, raise_if_not_found=False),
                self.env.ref(
                    xmlid.removesuffix("menu") + "action", raise_if_not_found=False
                ),
            )
            for xmlid in MENUS
        ]

    @api.model
    def _pan_arrange_direct_debit(self):
        """In each language: OCA's translation of its own name would stay"""
        above = self.env.ref(OURS)
        found = self._pan_menus_and_actions()
        for number, (menu, _action) in enumerate(found, 1):
            if menu:
                menu.write({"parent_id": above.id, "sequence": number * 10})
        languages = [code for code, _name in self.env["res.lang"].get_installed()]
        for lang in sorted(languages, key=lambda code: code != "en_US"):
            names = self.with_context(lang=lang)._pan_menu_names()
            for name, records in zip(names, found, strict=True):
                for record in filter(None, records):
                    record.with_context(lang=lang).name = name

    @api.model
    def _pan_direct_debit_menus_back(self):
        """Uninstall: a menu under ours would become an app of its own"""
        above = self.env.ref(RECEIVABLES)
        for (name, sequence), records in zip(
            OCA, self._pan_menus_and_actions(), strict=True
        ):
            for record in filter(None, records):
                languages = record.get_field_translations("name")[0]
                record.with_context(lang="en_US").name = name
                record.update_field_translations(
                    "name",
                    {
                        value["lang"]: False
                        for value in languages
                        if value["lang"] != "en_US"
                    },
                )
            if records[0]:
                records[0].write({"parent_id": above.id, "sequence": sequence})
        modules = {xmlid.split(".")[0] for xmlid in MENUS}
        self.env["ir.module.module"].search(
            [("name", "in", list(modules))]
        )._update_translations()
