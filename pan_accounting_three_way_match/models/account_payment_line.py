# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import fields, models
from odoo.exceptions import UserError


class AccountPaymentLine(models.Model):
    _inherit = "account.payment.line"

    pan_should_be_paid = fields.Selection(
        related="move_line_id.move_id.pan_should_be_paid"
    )

    def _pan_not_to_pay(self):
        """What to say about the bills that are not to be paid. Asked anew: the answer on
        a bill can be from before the goods went back."""
        lines = self.filtered(lambda ln: ln.order_id.payment_type == "outbound")
        held = lines.move_line_id.move_id._pan_held()
        labels = dict(
            self.env["account.move"]
            ._fields["pan_should_be_paid"]
            ._description_selection(self.env)
        )
        return [
            self.env._(
                "%(bill)s: Should Be Paid is %(answer)s. %(reason)s\n"
                "Remove payment line %(line)s, or set the bill to Yes.",
                bill=line.move_line_id.move_id.display_name,
                answer=labels[held[line.move_line_id.move_id]],
                reason=line.move_line_id.move_id.pan_should_be_paid_reason or "",
                line=line.name,
            )
            for line in lines
            if line.move_line_id.move_id in held
        ]

    def _draft2open_payment_line_check(self):
        return super()._draft2open_payment_line_check() + self._pan_not_to_pay()


class AccountPaymentOrder(models.Model):
    _inherit = "account.payment.order"

    def open2generated(self):
        if errors := self.payment_line_ids._pan_not_to_pay():
            raise UserError("\n".join(errors))
        return super().open2generated()
