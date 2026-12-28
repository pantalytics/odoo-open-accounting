# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import fields, models


class AccountMove(models.Model):
    _inherit = "account.move"

    pan_transfer_id = fields.Many2one(
        "pan.transfer",
        string="Automatic Transfer",
        readonly=True,
        copy=False,
        index="btree_not_null",
        ondelete="set null",
        check_company=True,
    )

    def _pan_flow_fields(self):
        return super()._pan_flow_fields() | {"pan_transfer_id"}

    def action_pan_transfer(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "res_model": "pan.transfer",
            "view_mode": "form",
            "res_id": self.pan_transfer_id.id,
        }
