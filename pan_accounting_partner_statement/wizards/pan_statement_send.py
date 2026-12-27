# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import fields, models


class PanStatementSend(models.TransientModel):
    _name = "pan.statement.send"
    _description = "Send Statements"

    wizard_model = fields.Char(required=True, readonly=True)
    wizard_id = fields.Many2oneReference(
        model_field="wizard_model", required=True, readonly=True
    )
    customer_count = fields.Integer(string="Customers", readonly=True)
    without_email = fields.Text(string="No Email Address", readonly=True)

    def action_send(self):
        self.ensure_one()
        return self.env[self.wizard_model].browse(self.wizard_id).action_send()
