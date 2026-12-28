# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, fields, models


class AccountPaymentRegister(models.TransientModel):
    _inherit = "account.payment.register"

    pan_held_bills = fields.Char(
        "Bills Not to Be Paid", compute="_compute_pan_held_bills"
    )

    @api.depends("line_ids")
    def _compute_pan_held_bills(self):
        for wizard in self:
            held = list(wizard.line_ids.move_id._pan_held())
            names = ", ".join(bill.display_name for bill in held[:10])
            wizard.pan_held_bills = (
                self.env._(
                    "%(names)s and %(count)s more", names=names, count=len(held) - 10
                )
                if len(held) > 10
                else names
            )
