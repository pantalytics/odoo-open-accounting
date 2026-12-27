# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, models

HIDDEN = ("1", "True")


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    @api.model
    def _get_view(self, view_id=None, view_type="form", **options):
        """Here and not in a view: it depends on what else is installed"""
        arch, view = super()._get_view(view_id, view_type, **options)
        if view_type != "form":
            return arch, view
        # OCA's currency_rate_update does what Enterprise's advert is for
        if "currency_rates_autoupdate" in self._fields:
            for setting in arch.xpath("//setting[@id='update_exchange_rates']"):
                setting.set("invisible", "1")
        # A heading of which everything is hidden
        for block in arch.xpath("//app[@name='account']//block"):
            parts = block.xpath("*")
            if parts and all(part.get("invisible") in HIDDEN for part in parts):
                block.set("invisible", "1")
        return arch, view
