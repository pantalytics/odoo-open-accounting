# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
from odoo import api, models


class IrModuleModule(models.Model):
    _inherit = "ir.module.module"

    @api.model
    def _load_module_terms(self, modules, langs, overwrite=False):
        """After Odoo's own translations, also those of a language installed later."""
        res = super()._load_module_terms(modules, langs, overwrite=overwrite)
        if {"account", "pan_accounting"}.intersection(modules):
            self.env["ir.ui.menu"]._pan_accounting_name()
        return res
