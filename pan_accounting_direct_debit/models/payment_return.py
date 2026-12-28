# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools import SQL, float_compare


class PaymentReturnReason(models.Model):
    _inherit = "payment.return.reason"

    pan_ends_mandate = fields.Boolean(
        string="Revokes the Mandate",
        help="The bank says that the mandate or the bank account is gone, so nothing more "
        "is collected with it.",
    )


class PaymentReturn(models.Model):
    _inherit = "payment.return"

    @api.model
    def _pan_register(
        self, payment, day, reason=None, fee=0.0, account=None, info=None
    ):
        """The bank took this collection back"""
        journal = payment.journal_id
        account = account or journal._pan_fee_account()
        if fee and not account:
            raise UserError(
                self.env._(
                    "Fill in the Default Charges Account on bank journal %s first.",
                    journal.display_name,
                )
            )
        returned = self.with_company(payment.company_id).create(
            {
                "company_id": payment.company_id.id,
                "journal_id": journal.id,
                "payment_method_line_id": payment.payment_method_line_id.id,
                "date": day,
                "line_ids": [
                    fields.Command.create(
                        {
                            "date": day,
                            "partner_id": payment.partner_id.id,
                            "reference": payment.memo,
                            "concept": payment.payment_reference,
                            "move_line_ids": [
                                fields.Command.set(payment._pan_customer_items().ids)
                            ],
                            "amount": payment.amount,
                            "reason_id": reason.id if reason else False,
                            "reason_additional_information": info,
                            "expense_amount": fee,
                            "expense_account": account.id if fee else False,
                        }
                    )
                ],
            }
        )
        returned.action_confirm()
        return returned

    def _pan_payments(self):
        return self.line_ids.move_line_ids.move_id.origin_payment_id.filtered(
            lambda p: p.payment_method_id.code == "sepa_direct_debit"
        )

    def _pan_outstanding_items(self):
        """What the bank takes from us with these: the money back and its fee"""
        accounts = self._pan_payments().outstanding_account_id
        return self.move_id.line_ids.filtered(lambda i: i.account_id in accounts)

    def _prepare_move_line(self, move, total_amount):
        """On the account that the collection was on, also when the bank journal has
        another one since"""
        vals = super()._prepare_move_line(move, total_amount)
        if payments := self._pan_payments():
            vals["account_id"] = payments.outstanding_account_id[:1].id
        return vals

    def action_confirm(self):
        """OCA books it. Here the collections know that they were returned, once, and so
        do their mandates and the people who read the invoice."""
        self.ensure_one()
        if self.state not in ("draft", "imported"):
            raise UserError(self.env._("%s is confirmed already.", self.name))
        currency = self.company_id.currency_id
        if not self.line_ids or any(
            currency.is_zero(ln.amount) for ln in self.line_ids
        ):
            raise UserError(self.env._("Add the collections with their amounts first."))
        payments = self.line_ids.move_line_ids.move_id.origin_payment_id
        ours = payments.filtered(
            lambda p: p.payment_method_id.code == "sepa_direct_debit"
        )
        if not ours:
            return super().action_confirm()
        if payments != ours or len(ours.outstanding_account_id) != 1:
            raise UserError(
                self.env._("Register the returns of each payment method on its own.")
            )
        # The second of two at once is told to start again, and then finds it done
        self.env.cr.execute(
            SQL(
                "UPDATE account_payment SET write_date = write_date WHERE id IN %s",
                tuple(ours.ids),
            )
        )
        ours.invalidate_recordset(["pan_return_id"])
        done = ours.filtered("pan_return_id")
        if done:
            raise UserError(
                self.env._(
                    "Returned already: %s.", ", ".join(done.mapped("display_name"))
                )
            )
        # Odoo leaves an entry of later in draft
        if self.date > fields.Date.context_today(self):
            raise UserError(self.env._("The return date is in the future."))
        if ours.company_id != self.company_id:
            raise UserError(self.env._("The collection is of another company."))
        for line in self.line_ids:
            total = sum(line.move_line_ids.mapped("credit"))
            if float_compare(line.amount, total, 2):
                raise UserError(
                    self.env._(
                        "The bank returns a collection as a whole: %(payment)s was "
                        "%(amount).2f. Fill in what is on top of that as charges.",
                        payment=", ".join(line.move_line_ids.move_id.mapped("name")),
                        amount=total,
                    )
                )
        self.payment_method_line_id = ours.payment_method_line_id
        if self.journal_id != ours.journal_id:
            self.journal_id = ours.journal_id
        invoices = {
            line: line.move_line_ids.matched_debit_ids.debit_move_id.move_id
            for line in self.line_ids
        }
        result = super().action_confirm()
        ours.sudo().pan_return_id = self
        for line in self.line_ids:
            line._pan_tell(invoices[line])
        return result

    def action_cancel(self):
        """OCA matches the collection with the invoices again. Not when the bank has the
        return, or when somebody paid or collected in the meantime."""
        for returned in self:
            payments = self.env["account.payment"].search(
                [("pan_return_id", "=", returned.id)]
            )
            if not payments:
                continue
            items = returned._pan_outstanding_items()
            if items.matched_debit_ids or items.matched_credit_ids:
                raise UserError(
                    self.env._(
                        "%s is matched with the bank statement. Undo that first.",
                        returned.name,
                    )
                )
            again = payments.payment_line_ids.move_line_id.filtered(
                lambda item: (
                    item.reconciled
                    or item.payment_line_ids.filtered(
                        lambda ln: ln.order_id.state in ("open", "generated")
                    )
                )
            )
            if again:
                raise UserError(
                    self.env._(
                        "Paid or collected again since: %s.",
                        ", ".join(again.move_id.mapped("display_name")),
                    )
                )
            payments.sudo().pan_return_id = False
        return super().action_cancel()

    def unlink(self):
        if self.filtered(lambda returned: returned.move_id):
            self._check_can_unlink()
        return super().unlink()


class PaymentReturnLine(models.Model):
    _inherit = "payment.return.line"

    def _find_match(self):
        """OCA looks at invoice numbers and labels, in all companies of the user. What the
        bank repeats is the reference of the collection."""
        for line in self:
            if line.move_line_ids or not line.reference:
                continue
            payment = self.env["account.payment"].search(
                [
                    ("company_id", "=", line.return_id.company_id.id),
                    ("journal_id", "=", line.return_id.journal_id.id),
                    ("memo", "=", line.reference),
                    ("payment_order_id.state", "=", "uploaded"),
                    ("payment_type", "=", "inbound"),
                ]
            )
            if len(payment) == 1:
                line.move_line_ids = payment._pan_customer_items()
        for returned in self.return_id:
            lines = self.filtered(lambda ln, r=returned: ln.return_id == r)
            super(
                PaymentReturnLine,
                lines.with_context(allowed_company_ids=returned.company_id.ids),
            )._find_match()
        return None

    def _prepare_expense_lines_vals(self, move):
        """OCA takes the fee off the bank account here, and then the bank line does it
        again. It is on its way, like the money that goes back."""
        lines = super()._prepare_expense_lines_vals(move)
        if payments := self.return_id._pan_payments():
            lines[0]["account_id"] = payments.outstanding_account_id[:1].id
        return lines

    def _pan_tell(self, invoices):
        """The mandate goes when the bank says so. One for a single or a last collection
        was not used up when that collection came back."""
        self.ensure_one()
        reason = self.reason_id
        text = reason.display_name or self.env._("no reason given")
        if self.reason_additional_information:
            text = f"{text}: {self.reason_additional_information}"
        for invoice in invoices:
            invoice.message_post(
                body=self.env._("The bank returned the collection: %s", text)
            )
        payments = self.move_line_ids.move_id.origin_payment_id
        mandates = payments.payment_line_ids.mandate_id
        if reason.pan_ends_mandate:
            for mandate in mandates.filtered(lambda m: m.state != "cancel"):
                mandate.write({"state": "cancel", "pan_reason": text})
            return
        spent = mandates.filtered(lambda m: m.state == "expired")
        payments.payment_order_id._pan_mandates_back(spent) if spent else None
