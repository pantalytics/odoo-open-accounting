# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import fields, models


class VatConfirm(models.TransientModel):
    _name = "pan.l10n.nl.vat.confirm"
    _description = "Post a VAT Return with Open Points"

    statement_id = fields.Many2one(
        "l10n.nl.vat.statement", required=True, readonly=True, ondelete="cascade"
    )
    step = fields.Selection(
        [("post", "Post"), ("finalize", "Finalize")], required=True, readonly=True
    )
    messages = fields.Text(related="statement_id.pan_check_messages")

    def confirm(self):
        self.ensure_one()
        if self.step == "finalize":
            self.statement_id.finalize()
        else:
            self.statement_id.post()
        return {"type": "ir.actions.act_window_close"}
