# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import models
from odoo.exceptions import UserError


class AccountPaymentLine(models.Model):
    _inherit = "account.payment.line"

    def _compute_partner_bank_id(self):
        """The bank account on a vendor's credit note is ours, to receive money on. Taken
        off a payment it goes with the bills, to the account they are paid to."""
        result = super()._compute_partner_bank_id()
        for line in self:
            bank = line.partner_bank_id
            if (
                bank
                and line.order_id.payment_type == "outbound"
                and line.move_line_id.move_id.move_type == "in_refund"
                and bank.partner_id == line.company_id.partner_id != line.partner_id
            ):
                paid_to = (line.order_id.payment_line_ids - line).filtered(
                    lambda ln, vendor=line.partner_id: ln.partner_id == vendor
                )
                accounts = paid_to.partner_bank_id or line.partner_id.bank_ids.sorted(
                    lambda account: not account.allow_out_payment
                )
                line.partner_bank_id = accounts[:1]
        return result

    def _pan_paid_already(self):
        """What changed since the line was added: another payment of the same bill, or
        less left to pay than the line says."""
        self.ensure_one()
        item = self.move_line_id
        if not item:
            return False
        others = (item.payment_line_ids - self).filtered(
            lambda ln: (
                ln.order_id == self.order_id
                or ln.order_id.state in ("open", "generated")
                or "in_process" in ln.payment_ids.mapped("state")
            )
        )
        registered = item.move_id.matched_payment_ids.filtered(
            lambda p: (
                p.state == "in_process" and not p.move_id and not p.payment_order_id
            )
        )
        left = abs(item.amount_residual_currency)
        too_much = (
            self.currency_id == item.currency_id
            and self.currency_id.compare_amounts(abs(self.amount_currency), left) > 0
        )
        if others or registered or item.reconciled or too_much:
            return self.env._(
                "%(bill)s is paid already, or has less left to pay than payment line "
                "%(line)s says. Remove the line, or correct its amount.",
                bill=item.move_id.display_name,
                line=self.name,
            )
        return False

    def _draft2open_payment_line_check(self):
        errors = super()._draft2open_payment_line_check()
        if error := self._pan_paid_already():
            errors.append(error)
        return errors


class AccountPaymentOrder(models.Model):
    _inherit = "account.payment.order"

    def open2generated(self):
        """Last look before the file for the bank is made."""
        errors = [
            error for ln in self.payment_line_ids if (error := ln._pan_paid_already())
        ]
        if errors:
            raise UserError("\n".join(errors))
        return super().open2generated()
