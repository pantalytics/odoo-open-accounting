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

# (menu, name and sequence, name and sequence of OCA)
MENUS = (
    (ORDERS + "menu", ("Collection Orders", 10), ("Debit Orders", 17)),
    (MANDATES + "menu", ("Mandates", 20), ("Banking Mandates", 19)),
    (
        RETURNS + "menu",
        ("Returned Collections", 30),
        ("Customer Payment Returns", 20),
    ),
)


class ResCompany(models.Model):
    _inherit = "res.company"

    @api.model
    def _pan_arrange_direct_debit(self, back=False):
        def ref(xmlid):
            return self.env.ref(xmlid, raise_if_not_found=False)

        above = ref(RECEIVABLES if back else OURS) or ref(RECEIVABLES)
        for xmlid, ours, oca in MENUS:
            name, sequence = oca if back else ours
            if menu := ref(xmlid):
                menu.write({"name": name, "sequence": sequence, "parent_id": above.id})
            if action := ref(xmlid.removesuffix("menu") + "action"):
                action.name = name

    @api.model
    def _pan_direct_debit_menus_back(self):
        """Uninstall: a menu under ours would become an app of its own"""
        self._pan_arrange_direct_debit(back=True)
