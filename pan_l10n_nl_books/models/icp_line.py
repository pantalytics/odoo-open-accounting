# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, fields, models


class PanL10nNlIcpLine(models.Model):
    """One customer on the ICP declaration (opgaaf intracommunautaire
    prestaties): its VAT number and what was supplied to it in the period."""

    _name = "pan.l10n.nl.icp.line"
    _description = "ICP declaration line"
    _order = "company_id, country_code, vat, id"

    statement_id = fields.Many2one(
        "l10n.nl.vat.statement", required=True, ondelete="cascade", index=True
    )
    company_id = fields.Many2one(
        "res.company",
        readonly=True,
        help="In a fiscal unit each company files its own ICP declaration, with its own "
        "VAT number.",
    )
    company_vat = fields.Char(
        string="Company VAT number", related="company_id.vat", related_sudo=True
    )
    partner_id = fields.Many2one("res.partner", string="Customer", readonly=True)
    country_code = fields.Char(readonly=True)
    vat = fields.Char(string="VAT number", readonly=True)
    currency_id = fields.Many2one(related="statement_id.currency_id")
    amount_goods = fields.Monetary(string="Goods", readonly=True)
    amount_services = fields.Monetary(string="Services", readonly=True)
    amount_abc = fields.Monetary(
        string="ABC supplies (simplified)",
        readonly=True,
        help="Triangular supplies under the simplified ABC scheme, which the "
        "ICP declaration asks for separately (its question 3b).",
    )
    amount_total = fields.Monetary(string="Total", compute="_compute_amount_total")

    @api.depends("amount_goods", "amount_services", "amount_abc")
    def _compute_amount_total(self):
        for line in self:
            line.amount_total = (
                line.amount_goods + line.amount_services + line.amount_abc
            )
