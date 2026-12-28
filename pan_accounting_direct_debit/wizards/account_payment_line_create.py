# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import models
from odoo.fields import Domain


class AccountPaymentLineCreate(models.TransientModel):
    _inherit = "account.payment.line.create"

    def _pan_is_collection(self):
        return self.order_id.payment_method_id.code == "sepa_direct_debit"

    def _prepare_move_line_domain(self):
        """OCA proposes the invoices only, so a customer with a credit note pays too much"""
        domain = super()._prepare_move_line_domain()
        if not self._pan_is_collection():
            return domain
        credit_notes = Domain(
            [("credit", ">", 0), ("move_id.move_type", "=", "out_refund")]
        )

        def with_credit_notes(condition):
            field = condition.field_expr
            if field == "debit":
                return condition | credit_notes
            if field == "date_maturity":
                return condition | Domain("move_id.move_type", "=", "out_refund")
            return condition

        return domain.map_conditions(with_credit_notes)

    def populate(self):
        """Not from a customer who gets money from us"""
        action = super().populate()
        if self._pan_is_collection():
            for items in self.move_line_ids.grouped(
                lambda item: item.partner_id.commercial_partner_id
            ).values():
                if sum(items.mapped("amount_residual")) <= 0:
                    self.move_line_ids -= items
            self._pan_check_found()
        return action

    def create_payment_lines(self):
        if self._pan_is_collection():
            for move in self.move_line_ids.move_id.filtered("mandate_required"):
                move._pan_renew_mandate()
        return super().create_payment_lines()
