# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import fields, models
from odoo.exceptions import UserError


class AccountMove(models.Model):
    _inherit = "account.move"

    pan_tax_closing_id = fields.Many2one(
        "pan.tax.closing",
        string="Tax Closing",
        readonly=True,
        copy=False,
        index="btree_not_null",
        ondelete="set null",
    )

    def _pan_flow_fields(self):
        return super()._pan_flow_fields() | {"pan_tax_closing_id"}

    def button_draft(self):
        """The closing would say that the VAT is moved while it is not"""
        if not self.env.context.get("pan_tax_closing_reset"):
            for move in self.sudo():
                if (
                    move.state == "posted"
                    and move.pan_tax_closing_id.state == "posted"
                    and not move._pan_is_reversed()
                ):
                    raise UserError(
                        self.env._(
                            "%(entry)s belongs to %(closing)s. Reset that to draft.",
                            entry=move.name,
                            closing=move.pan_tax_closing_id.display_name,
                        )
                    )
        return super().button_draft()

    def action_pan_tax_closing(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "res_model": "pan.tax.closing",
            "view_mode": "form",
            "res_id": self.pan_tax_closing_id.id,
        }
