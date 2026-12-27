# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, fields, models
from odoo.exceptions import UserError


class AccountPayment(models.Model):
    _inherit = "account.payment"

    pan_return_id = fields.Many2one(
        "payment.return",
        string="Returned by the Bank",
        readonly=True,
        copy=False,
        index="btree_not_null",
        ondelete="set null",
    )
    pan_can_return = fields.Boolean(compute="_compute_pan_can_return")

    @api.depends(
        "payment_method_id.code", "order_state", "pan_return_id", "move_id.state"
    )
    def _compute_pan_can_return(self):
        for payment in self:
            payment.pan_can_return = (
                payment.payment_method_id.code == "sepa_direct_debit"
                and payment.order_state == "uploaded"
                and payment.move_id.state == "posted"
                and not payment.pan_return_id
            )

    def _pan_outstanding_items(self):
        """What is on its way from the bank, or was"""
        return self.move_id.line_ids.filtered(
            lambda item: (
                item.account_id == item.move_id.origin_payment_id.outstanding_account_id
            )
        )

    def _pan_customer_items(self):
        return self.move_id.line_ids.filtered(
            lambda item: item.account_id.account_type == "asset_receivable"
        )

    def action_draft(self):
        """The return has its own entry, that would be left behind"""
        returned = self.filtered("pan_return_id")
        if returned:
            raise UserError(
                self.env._(
                    "%s was returned by the bank. Cancel the return first.",
                    ", ".join(returned.mapped("display_name")),
                )
            )
        return super().action_draft()

    def action_pan_return(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Returned by the Bank"),
            "res_model": "pan.collection.return",
            "view_mode": "form",
            "target": "new",
            "context": {"default_payment_id": self.id},
        }
