# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, fields, models

from odoo.addons.pan_accounting.models.flow_fields import checked_values, refuse


class AccountAssetLine(models.Model):
    _inherit = "account.asset.line"
    # Two lines on one day: in the order in which they were made
    _order = "type, line_date, id"

    pan_date_from = fields.Date("Period Start", readonly=True)
    pan_date_to = fields.Date("Period End", readonly=True)
    pan_change_id = fields.Many2one(
        "pan.asset.change",
        "Value Decrease",
        readonly=True,
        copy=False,
        index="btree_not_null",
    )

    def _pan_flow_fields(self):
        """See pan.flow.fields"""
        return {"pan_change_id"}

    @api.model_create_multi
    def create(self, vals_list):
        return super().create(checked_values(self, vals_list))

    def write(self, vals):
        if not self.env.su and self._pan_flow_fields() & set(vals):
            refuse(self.env)
        return super().write(vals)

    def _pan_is_posted(self):
        """As OCA sees it: what was posted before Odoo counts too"""
        return bool(self.move_id or self.init_entry)

    def unlink_move(self):
        """The entry of a value decrease goes with what else changed that day."""
        if changes := self.pan_change_id:
            self.check_access("write")
            changes.action_undo()
        others = self.exists().filtered(lambda line: not line.pan_change_id)
        return super(AccountAssetLine, others).unlink_move() if others else True
