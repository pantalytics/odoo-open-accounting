# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, models
from odoo.exceptions import UserError


class PanFlowFields(models.AbstractModel):
    """Fields that only the buttons write. Readonly on the screen does not stop a call
    from outside: a posted record would be draft again, could be deleted, and its entries
    would stay in the books. The buttons themselves write with sudo."""

    _name = "pan.flow.fields"
    _description = "Fields That Only the Buttons Write"

    def _pan_flow_fields(self):
        return {"state"}

    def _pan_check_flow(self, names):
        if not self.env.su and self._pan_flow_fields() & set(names):
            raise UserError(self.env._("This changes with the buttons only."))

    @api.model_create_multi
    def create(self, vals_list):
        defaults = [
            key.removeprefix("default_")
            for key in self.env.context
            if key.startswith("default_")
        ]
        for names in [*vals_list, defaults]:
            self._pan_check_flow(names)
        return super().create(vals_list)

    def write(self, vals):
        self._pan_check_flow(vals)
        return super().write(vals)
