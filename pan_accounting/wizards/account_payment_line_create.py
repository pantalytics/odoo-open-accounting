# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import models
from odoo.exceptions import UserError


class AccountPaymentLineCreate(models.TransientModel):
    _inherit = "account.payment.line.create"

    def populate(self):
        action = super().populate()
        self._pan_check_found()
        return action

    def _pan_check_found(self):
        """OCA shows an empty list. "Same" passes over every bill without a method."""
        if self.move_line_ids:
            return
        if self.payment_mode == "same":
            raise UserError(
                self.env._(
                    "Nothing found with payment method %s. Same or Empty also finds what "
                    "has no payment method.",
                    self.order_id.payment_method_line_id.display_name,
                )
            )
        raise UserError(self.env._("Nothing found."))
