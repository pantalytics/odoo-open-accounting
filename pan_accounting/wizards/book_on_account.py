# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, fields, models


class PanBookOnAccount(models.TransientModel):
    _name = "pan.book.on.account"
    _description = "Book on Account"
    _inherit = ["pan.own.source"]
    _pan_source = "line_id"

    line_id = fields.Many2one(
        "account.bank.statement.line", required=True, ondelete="cascade"
    )
    question = fields.Char(compute="_compute_question")

    @api.depends("line_id")
    def _compute_question(self):
        for wizard in self:
            line = wizard.line_id
            contact = line._pan_on_account_of() or line.partner_id
            count = len(line._pan_open_items(contact))
            values = {
                "contact": contact.commercial_partner_id.display_name,
                "count": count,
            }
            wizard.question = (
                self.env._(
                    "Book on account of %(contact)s? 1 item is still open.", **values
                )
                if count == 1
                else self.env._(
                    "Book on account of %(contact)s? %(count)s items are still open.",
                    **values,
                )
            )

    def action_book(self):
        self.ensure_one()
        # the screen passes on the context of the button that asked
        self.line_id.with_context(pan_ask_first=False).reconcile_bank_line()
        return {"type": "ir.actions.act_window_close"}
