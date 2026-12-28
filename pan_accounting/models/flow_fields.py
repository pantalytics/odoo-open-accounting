# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, models
from odoo.exceptions import UserError


def refuse(env):
    raise UserError(env._("This changes with the buttons only."))


def defaults_given(model):
    """What a new record gets without anybody saying so: from the context of a call, and
    from the defaults that users may keep of their own"""
    return {
        **model.env["ir.default"]._get_model_defaults(model._name),
        **{
            key.removeprefix("default_"): value
            for key, value in model.env.context.items()
            if key.startswith("default_")
        },
    }


def checked_values(model, vals_list):
    """The values of new records. A user gives none that a flow owns. A flow itself does
    not take them from a default: that would be one of the user who pressed the button."""
    owned = model._pan_flow_fields()
    given = {name for name, value in defaults_given(model).items() if value} & owned
    if not model.env.su:
        if given or any(vals.get(name) for vals in vals_list for name in owned):
            refuse(model.env)
        return vals_list
    if not given:
        return vals_list
    own = {}
    for name in given:
        field = model._fields[name]
        empty = [] if field.type in ("one2many", "many2many") else False
        own[name] = field.default(model) if field.default else empty
    return [{**own, **vals} for vals in vals_list]


class PanFlowFields(models.AbstractModel):
    """Fields that only the buttons write. Readonly on the screen does not stop a call
    from outside: a posted record would be draft again, could be deleted, and its entries
    would stay in the books. The buttons themselves write with sudo."""

    _name = "pan.flow.fields"
    _description = "Fields That Only the Buttons Write"

    def _pan_flow_fields(self):
        return {"state"}

    @api.model_create_multi
    def create(self, vals_list):
        return super().create(checked_values(self, vals_list))

    def write(self, vals):
        if not self.env.su and self._pan_flow_fields() & set(vals):
            refuse(self.env)
        return super().write(vals)
