# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, fields, models


class VatConfirm(models.TransientModel):
    _name = "pan.l10n.nl.vat.confirm"
    _description = "Post a VAT Return with Open Points"

    statement_id = fields.Many2one(
        "l10n.nl.vat.statement", required=True, readonly=True, ondelete="cascade"
    )
    step = fields.Selection(
        [("post", "Post"), ("finalize", "Finalize")], required=True, readonly=True
    )
    messages = fields.Text(compute="_compute_messages", compute_sudo=False)

    @api.model_create_multi
    def create(self, vals_list):
        """Only for a return that this user may read. Not a constraint: Odoo runs those
        as the superuser."""
        wizards = super().create(vals_list)
        wizards.statement_id.check_access("read")
        return wizards

    def write(self, vals):
        res = super().write(vals)
        self.statement_id.check_access("read")
        return res

    @api.depends("statement_id.pan_check_messages")
    def _compute_messages(self):
        for wizard in self:
            statement = wizard.statement_id._origin
            statement.check_access("read")
            wizard.messages = statement.pan_check_messages

    def confirm(self):
        self.ensure_one()
        if self.step == "finalize":
            self.statement_id.finalize()
        else:
            self.statement_id.post()
        return {"type": "ir.actions.act_window_close"}
