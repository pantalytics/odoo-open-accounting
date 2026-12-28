# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, models
from odoo.fields import Domain


class IrUiMenu(models.Model):
    _inherit = "ir.ui.menu"

    @api.model
    def _pan_dutch_menus(self, companies):
        in_scheme = Domain("id", "in", companies.sudo().root_id.ids) & Domain(
            "pan_kor_start", "!=", False
        )
        return super()._pan_dutch_menus(companies) | {
            "pan_l10n_nl_kor.menu_kor_overview": (
                (self.env["res.company"], in_scheme),
                None,
            )
        }
