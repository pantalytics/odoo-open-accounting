# Copyright 2004-2010 Tiny SPRL
# Copyright 2018 ACSONE SA/NV
# Copyright 2020 Coop IT Easy SC
# Copyright 2026 Pantalytics B.V. (port to 19.0)
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import api, fields, models


class VATListingClients(models.TransientModel):
    _name = "partner.vat.list.client"
    _description = "Annual Client Listing Customer"

    list_id = fields.Many2one("partner.vat.list", required=True, ondelete="cascade")
    currency_id = fields.Many2one(related="list_id.currency_id")
    seq = fields.Integer("Sequence", compute="_compute_seq")
    partner_ids = fields.Many2many("res.partner", string="Customers")
    name = fields.Char("Client Name")
    vat = fields.Char("VAT")
    turnover = fields.Monetary("Base Amount")
    vat_amount = fields.Monetary("VAT Amount")
    issue = fields.Char("To Correct")

    @api.depends("list_id.partner_ids")
    def _compute_seq(self):
        self.seq = 0
        for vat_list in self.list_id:
            for seq, client in enumerate(vat_list.partner_ids, start=1):
                client.seq = seq

    def action_open_customer(self):
        return self.list_id._open_customers(self.partner_ids)
