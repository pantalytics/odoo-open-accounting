# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import fields, models


class AccountMove(models.Model):
    _inherit = "account.move"

    pan_loan_id = fields.Many2one(
        "pan.loan",
        string="Loan",
        readonly=True,
        copy=False,
        index="btree_not_null",
        ondelete="set null",
        check_company=True,
    )

    def _pan_flow_fields(self):
        return super()._pan_flow_fields() | {"pan_loan_id"}

    def _pan_loans(self):
        """The loans these entries, or the entries they reverse, are of"""
        moves = self.sudo()
        return (moves.pan_loan_id | moves.reversed_entry_id.pan_loan_id).exists()

    def _pan_loans_changed(self, loans):
        if not self.env.context.get("pan_loan_undo"):
            loans._pan_update_state()

    def _post(self, soft=True):
        for move in self.filtered(lambda m: m.reversed_entry_id and m.state == "draft"):
            origin = move.reversed_entry_id
            while origin.reversed_entry_id:
                origin = origin.reversed_entry_id
            # The payment is made again on its own day. Taken back on another, it would
            # be there twice in between.
            if origin.sudo().pan_loan_id and move.date != origin.date:
                move.date = origin.date
        posted = super()._post(soft)
        loans = posted._pan_loans()
        loans._pan_match()
        loans._pan_update_state()
        return posted

    def button_draft(self):
        result = super().button_draft()
        self._pan_loans_changed(self._pan_loans())
        return result

    def button_cancel(self):
        result = super().button_cancel()
        self._pan_loans_changed(self._pan_loans())
        return result

    def unlink(self):
        loans = self._pan_loans()
        result = super().unlink()
        self._pan_loans_changed(loans)
        return result

    def action_pan_loan(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "res_model": "pan.loan",
            "view_mode": "form",
            "res_id": self.pan_loan_id.id,
        }
