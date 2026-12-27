# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, models
from odoo.fields import Domain


class IrUiMenu(models.Model):
    _inherit = "ir.ui.menu"

    @api.model
    def _pan_dutch_menus(self, companies):
        in_group = Domain("company_id", "in", companies.ids) | Domain(
            "member_ids.company_id", "in", companies.ids
        )
        return super()._pan_dutch_menus(companies) | {
            "pan_l10n_nl_vat_group.menu_vat_group": (
                (self.env["pan.l10n.nl.vat.group"], in_group),
                self.env._("VAT Groups (NL)"),
            )
        }
