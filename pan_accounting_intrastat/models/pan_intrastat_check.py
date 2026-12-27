# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import fields, models


class PanIntrastatCheck(models.Model):
    _name = "pan.intrastat.check"
    _description = "Intrastat Check"
    _order = "blocking desc, sequence, id"
    _rec_name = "message"

    declaration_id = fields.Many2one(
        "intrastat.product.declaration", required=True, index=True, ondelete="cascade"
    )
    company_id = fields.Many2one(related="declaration_id.company_id", store=True)
    sequence = fields.Integer()
    blocking = fields.Boolean(
        string="Required", help="The declaration cannot be confirmed without this."
    )
    message = fields.Char(string="What Is Missing", required=True)
    record = fields.Reference(
        [
            ("product.product", "Product"),
            ("res.partner", "Contact"),
            ("account.move", "Invoice"),
            ("hs.code", "H.S. Code"),
            ("intrastat.product.declaration", "Declaration"),
        ],
        string="Where",
    )
    move_ids = fields.Many2many("account.move", string="Invoices")

    def action_open(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "res_model": self.record._name,
            "res_id": self.record.id,
            "views": [(False, "form")],
        }
