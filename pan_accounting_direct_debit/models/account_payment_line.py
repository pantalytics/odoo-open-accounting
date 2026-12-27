# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, fields, models
from odoo.tools.misc import format_date, formatLang


class AccountPaymentLine(models.Model):
    _inherit = "account.payment.line"

    pan_open_amount = fields.Monetary(
        string="To Collect When Added",
        currency_field="currency_id",
        readonly=True,
        copy=False,
    )
    pan_sequence_type = fields.Selection(
        [
            ("FRST", "First"),
            ("RCUR", "Recurring"),
            ("FNAL", "Final"),
            ("OOFF", "One-Off"),
        ],
        string="Sequence",
        compute="_compute_pan_sequence_type",
    )

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        for line in lines.filtered(lambda ln: ln._pan_is_collection()):
            line.pan_open_amount = line.move_line_id.amount_residual_currency
        return lines

    def _pan_is_collection(self):
        return self.order_id.payment_method_id.code == "sepa_direct_debit"

    @api.depends(
        "date",
        "communication_type",
        "mandate_id.type",
        "mandate_id.state",
        "mandate_id.pan_collected",
        "mandate_id.last_debit_date",
        "order_id.payment_line_ids.date",
    )
    def _compute_pan_sequence_type(self):
        """OCA has no first one. The bank may still ask for it with a new mandate."""
        for line in self:
            mandate = line.mandate_id
            if not mandate or not line._pan_is_collection():
                line.pan_sequence_type = False
            elif mandate.type == "oneoff":
                line.pan_sequence_type = "OOFF"
            elif mandate.state == "final":
                line.pan_sequence_type = "FNAL"
            elif line._pan_is_first():
                line.pan_sequence_type = "FRST"
            else:
                line.pan_sequence_type = "RCUR"

    def _pan_is_first(self):
        """Only the earliest payment of the first order. What goes in one payment with it
        is first too."""
        mandate = self.mandate_id
        if mandate._pan_was_collected() or (
            mandate._pan_orders_at_the_bank() - self.order_id
        ):
            return False
        lines = self.order_id.payment_line_ids.filtered(
            lambda ln: ln.mandate_id == mandate
        )
        first = lines.sorted(
            lambda ln: (ln.date or fields.Date.today(), ln.amount_currency <= 0, ln.id)
        )[:1]
        return self == first or (
            self.date == first.date
            and self.communication_type == first.communication_type == "free"
        )

    def _pan_is_only_payment(self):
        """Whether all that uses this mandate goes in one payment"""
        others = self.order_id.payment_line_ids.filtered(
            lambda ln: ln.mandate_id == self.mandate_id and ln != self
        )
        return not (self.mandate_id._pan_orders_at_the_bank() - self.order_id) and all(
            ln.date == self.date
            and ln.communication_type == self.communication_type == "free"
            for ln in others
        )

    @api.model
    def _lot_grouping_fields(self):
        return [*super()._lot_grouping_fields(), "pan_sequence_type"]

    def _prepare_account_payment_lot_vals(self, lot_sequence):
        vals = super()._prepare_account_payment_lot_vals(lot_sequence)
        if self.pan_sequence_type and "sequence_type" in vals:
            vals["sequence_type"] = self.pan_sequence_type
        return vals

    def _prepare_write_draft2open(self):
        dates = self.env.context.get("pan_dates") or {}
        if self.id in dates:
            return {"date": dates[self.id]}
        return super()._prepare_write_draft2open()

    def _pan_asked_date(self):
        """The day to ask the bank for: no bank takes money tomorrow or on a Sunday"""
        self.ensure_one()
        order, item = self.order_id, self.move_line_id
        method = order.payment_method_line_id
        if order.date_prefered == "due":
            return method._pan_collection_date(
                item.date_maturity or self.date, item.move_id.invoice_date
            )
        fixed = order.date_prefered == "fixed" and order.date_scheduled
        return method._pan_collection_date(fixed)

    # What must be right before the bank gets it --------------------------------------

    def _pan_paid_already(self):
        """For what is collected, in the words for a customer. A collection that the bank
        took back does not count, and one that was for a part leaves the rest open."""
        self.ensure_one()
        item = self.move_line_id
        if not self._pan_is_collection():
            return super()._pan_paid_already()
        if not item:
            return False
        names = {"invoice": item.move_id.display_name, "line": self.name}
        if item.parent_state != "posted":
            return self.env._(
                "%(invoice)s is not posted. Remove line %(line)s, or post the invoice.",
                **names,
            )
        others = (item.payment_line_ids - self).filtered(
            lambda ln: (
                ln.order_id == self.order_id
                or ln.order_id.state in ("open", "generated")
            )
        )
        if others:
            return self.env._(
                "%(invoice)s is collected already with order %(orders)s. Remove line "
                "%(line)s.",
                orders=", ".join(sorted(set(others.order_id.mapped("name")))),
                **names,
            )
        registered = item.move_id.matched_payment_ids.filtered(
            lambda p: p.state == "in_process" and not p.move_id
        )
        if item.reconciled or registered:
            return self.env._(
                "%(invoice)s is paid already, or has a payment on its way. Remove line "
                "%(line)s.",
                **names,
            )
        left, asked = item.amount_residual_currency, self.amount_currency
        compare = self.currency_id.compare_amounts
        if compare(asked, left) and (
            compare(self.pan_open_amount, left)
            or compare(abs(asked), abs(left)) > 0
            or asked * left < 0
        ):
            return self.env._(
                "%(invoice)s changed: %(left)s is open now, and line %(line)s collects "
                "%(asked)s. Correct the amount, or remove the line and add the invoice "
                "again.",
                left=formatLang(self.env, left, currency_obj=item.currency_id),
                asked=formatLang(self.env, asked, currency_obj=self.currency_id),
                **names,
            )
        return False

    def _pan_collection_errors(self):
        """All that is wrong with this line now, each with the name of what it is about"""
        self.ensure_one()
        mandate, item = self.mandate_id, self.move_line_id
        invoice = item.move_id.display_name or self.name
        customer = self.partner_id.commercial_partner_id
        errors = [self._pan_paid_already()]
        if not mandate:
            errors.append(
                self.env._(
                    "%(customer)s has no valid mandate, so %(invoice)s cannot be "
                    "collected.",
                    customer=customer.display_name,
                    invoice=invoice,
                )
            )
        else:
            errors.append(mandate._pan_refused(self.date))
            if mandate.type == "oneoff" and not self._pan_is_only_payment():
                errors.append(
                    self.env._(
                        "Mandate %(mandate)s of %(customer)s is for one collection only, "
                        "so %(invoice)s needs another mandate or another order.",
                        mandate=mandate.unique_mandate_reference,
                        customer=customer.display_name,
                        invoice=invoice,
                    )
                )
            if self.partner_bank_id != mandate.partner_bank_id:
                errors.append(
                    self.env._(
                        "Mandate %(mandate)s of %(customer)s has another bank account "
                        "now. Set the order back to draft.",
                        mandate=mandate.unique_mandate_reference,
                        customer=customer.display_name,
                    )
                )
            iban = mandate.partner_bank_id.sanitized_acc_number or ""
            if iban[:2] not in self.order_id._sepa_iban_prefix_list():
                errors.append(
                    self.env._(
                        "%(account)s of %(customer)s is not a SEPA account.",
                        account=iban,
                        customer=customer.display_name,
                    )
                )
        owners = customer | item.partner_id.commercial_partner_id
        if len(owners | mandate.partner_id.commercial_partner_id) > 1:
            errors.append(
                self.env._(
                    "%(invoice)s is of %(owner)s, but line %(line)s collects from "
                    "%(customer)s. Remove the line and add the invoice again.",
                    invoice=invoice,
                    owner=(item.partner_id or mandate.partner_id).display_name,
                    line=self.name,
                    customer=mandate.partner_id.display_name or customer.display_name,
                )
            )
        if self.currency_id.name != "EUR":
            errors.append(
                self.env._(
                    "%(invoice)s is in %(currency)s. SEPA direct debit is in euro only.",
                    invoice=invoice,
                    currency=self.currency_id.name,
                )
            )
        if (
            item.date_maturity
            and self.amount_currency > 0
            and (self.date < item.date_maturity)
        ):
            errors.append(
                self.env._(
                    "%(invoice)s is due on %(due)s, after the collection on %(day)s.",
                    invoice=invoice,
                    due=format_date(self.env, item.date_maturity),
                    day=format_date(self.env, self.date),
                )
            )
        return [error for error in errors if error]
