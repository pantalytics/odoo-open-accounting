# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, models

OURS = "pan_accounting_budget_analytic"


class IrModuleModule(models.Model):
    _inherit = "ir.module.module"

    @api.model
    def _load_module_terms(self, modules, langs, overwrite=False):
        """The OCA has a translation for words we changed ("Confirmed" is "Open" now), and
        a translation that is there stays. Ours go last."""
        res = super()._load_module_terms(modules, langs, overwrite=overwrite)
        if OURS in modules:
            super()._load_module_terms([OURS], langs, overwrite=True)
        return res
