# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, models
from odoo.exceptions import AccessError


class PanOwnSource(models.AbstractModel):
    """A window about a record that is given with it. What a window shows of that record is
    computed with all rights, also in an onchange that saves nothing. So this looks at the
    record first: somebody of another company could give any id."""

    _name = "pan.own.source"
    _description = "Window About a Record of the User"

    _pan_source = "company_id"

    def _pan_check_source(self, sources):
        if self.env.su or not sources:
            return
        if sources._name != "res.company":
            sources.check_access("read")
        # The rule on companies looks at the ones that are selected
        elif sources - self.env.user.company_ids:
            raise AccessError(self.env._("Choose one of your own companies."))

    def _pan_source_in(self, vals_list):
        name = self._pan_source
        values = [vals.get(name) for vals in vals_list]
        values.append(self.env.context.get(f"default_{name}"))
        ids = {value["id"] if isinstance(value, dict) else value for value in values}
        return self.env[self._fields[name].comodel_name].browse(filter(None, ids))

    @api.model_create_multi
    def create(self, vals_list):
        self._pan_check_source(self._pan_source_in(vals_list))
        records = super().create(vals_list)
        records._pan_check_source(records[self._pan_source])
        return records

    def write(self, vals):
        self._pan_check_source(self._pan_source_in([vals]))
        return super().write(vals)

    def onchange(self, values, field_names, fields_spec):
        self._pan_check_source(self._pan_source_in([values]))
        return super().onchange(values, field_names, fields_spec)
