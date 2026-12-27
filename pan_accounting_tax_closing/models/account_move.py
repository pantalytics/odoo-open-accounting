# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, fields, models
from odoo.exceptions import UserError

from odoo.addons.pan_accounting.models.flow_fields import refuse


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

    @api.constrains("pan_tax_closing_id")
    def _check_pan_tax_closing_company(self):
        """check_company does not know that a closing can be of several companies"""
        for move in self.sudo().filtered("pan_tax_closing_id"):
            if move.company_id not in move.pan_tax_closing_id._pan_companies():
                refuse(self.env)

    def _pan_check_tax_closing(self):
        """The closing and the return would say that the VAT is moved while it is not"""
        if self.env.context.get("pan_tax_closing_reset"):
            return
        for move in self.sudo():
            origin = move
            while origin.reversed_entry_id:
                origin = origin.reversed_entry_id
            closing = origin.pan_tax_closing_id
            if move.state == "posted" and closing.state == "posted":
                raise UserError(
                    self.env._(
                        "%(entry)s belongs to %(closing)s. Reset that to draft.",
                        entry=move.name,
                        closing=closing.display_name,
                    )
                )

    def button_draft(self):
        self._pan_check_tax_closing()
        return super().button_draft()

    def _reverse_moves(self, default_values_list=None, cancel=False):
        self._pan_check_tax_closing()
        return super()._reverse_moves(default_values_list, cancel)

    def action_pan_tax_closing(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "res_model": "pan.tax.closing",
            "view_mode": "form",
            "res_id": self.pan_tax_closing_id.id,
        }
