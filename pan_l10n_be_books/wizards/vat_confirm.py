# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, fields, models
from odoo.exceptions import UserError


class VatConfirm(models.TransientModel):
    _name = "pan.l10n.be.vat.confirm"
    _description = "Close a Belgian VAT Return with Open Points"

    return_id = fields.Many2one(
        "pan.l10n.be.vat.return", required=True, readonly=True, ondelete="cascade"
    )
    # What the person read, so that nobody agrees to something that came later
    messages = fields.Text(readonly=True)

    @api.model_create_multi
    def create(self, vals_list):
        """Only for a return that this user may read"""
        for vals in vals_list:
            vat_return = self.env["pan.l10n.be.vat.return"].browse(vals["return_id"])
            vat_return.check_access("read")
            vals["messages"] = vat_return.warnings
        return super().create(vals_list)

    def write(self, vals):
        raise UserError(self.env._("Open the return again."))

    def confirm(self):
        self.ensure_one()
        if (self.return_id.warnings or "") != (self.messages or ""):
            raise UserError(
                self.env._("Something changed. Close this window and look again.")
            )
        self.return_id._close()
        return {"type": "ir.actions.act_window_close"}
