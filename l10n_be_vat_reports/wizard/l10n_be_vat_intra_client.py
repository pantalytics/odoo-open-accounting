# Copyright 2004-2010 Tiny SPRL
# Copyright 2018 ACSONE SA/NV
# Copyright 2020 Coop IT Easy SC
# Copyright 2026 Pantalytics B.V. (port to 19.0)
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import api, fields, models


# todo: use common class for common fields and logic with
# partner.vat.list.client: seq, name, vatnum, country,...
class VATIntraClient(models.TransientModel):
    _name = "vat.intra.client"
    _description = "Intra-Community Listing Customer"
    _rec_name = "partner_name"

    intra_id = fields.Many2one("partner.vat.intra", required=True, ondelete="cascade")
    currency_id = fields.Many2one(related="intra_id.currency_id")
    seq = fields.Integer("Sequence", compute="_compute_seq")
    partner_ids = fields.Many2many("res.partner", string="Customers")
    partner_name = fields.Char("Client Name")
    vatnum = fields.Char("VAT number")
    vat = fields.Char("VAT")
    country = fields.Char()
    code = fields.Char()
    amount = fields.Monetary()
    issue = fields.Char("To Correct")

    @api.depends("intra_id.client_ids")
    def _compute_seq(self):
        self.seq = 0
        for intra in self.intra_id:
            for seq, client in enumerate(intra.client_ids, start=1):
                client.seq = seq

    def action_open_customer(self):
        return self.intra_id._open_customers(self.partner_ids)
