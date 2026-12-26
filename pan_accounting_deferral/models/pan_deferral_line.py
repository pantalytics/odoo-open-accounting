# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import fields, models


class PanDeferralLine(models.Model):
    _name = "pan.deferral.line"
    _description = "Deferred Amount"
    _order = "date, id"
    _rec_name = "origin_line_id"

    origin_line_id = fields.Many2one(
        "account.move.line",
        string="Invoice Line",
        required=True,
        readonly=True,
        index=True,
        ondelete="cascade",
    )
    origin_move_id = fields.Many2one(
        related="origin_line_id.move_id", string="Invoice", store=True, index=True
    )
    partner_id = fields.Many2one(related="origin_line_id.partner_id", store=True)
    account_id = fields.Many2one(related="origin_line_id.account_id", store=True)
    company_id = fields.Many2one(
        related="origin_line_id.company_id", store=True, index=True
    )
    currency_id = fields.Many2one(related="company_id.currency_id")
    kind = fields.Selection(
        [("revenue", "Revenue"), ("expense", "Expense")],
        string="Type",
        required=True,
        readonly=True,
    )
    deferred_account_id = fields.Many2one(
        "account.account", string="Deferred Account", required=True, readonly=True
    )
    date = fields.Date(required=True, readonly=True, index=True)
    amount = fields.Monetary(
        readonly=True, help="Recognized on this day, in the currency of the company"
    )
    move_id = fields.Many2one(
        "account.move",
        string="Journal Entry",
        readonly=True,
        index="btree_not_null",
        ondelete="set null",
    )
    move_state = fields.Selection(related="move_id.state", string="Status")
