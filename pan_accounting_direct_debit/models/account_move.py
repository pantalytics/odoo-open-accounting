# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools.misc import format_date, formatLang


class AccountMove(models.Model):
    _inherit = "account.move"

    pan_collection_date = fields.Date(
        string="Collection Date",
        compute="_compute_pan_collection_date",
        help="When the amount is collected from the customer's bank account. The invoice "
        "tells the customer.",
    )

    def _pan_is_collected(self):
        """Whether the customer does not have to do anything"""
        self.ensure_one()
        return (
            self.move_type == "out_invoice"
            and self.state != "cancel"
            and self.preferred_payment_method_line_id.pan_is_direct_debit
            and self.currency_id.name == "EUR"
            and bool(self.mandate_id)
            and not self.mandate_id._pan_refused()
        )

    def _pan_collections(self):
        """[(day, amount)] of what is still to come, by due date. With an order that is
        confirmed the day is known; before that it is when the bank can do it."""
        self.ensure_one()
        if not self._pan_is_collected():
            return []
        # Who sends invoices does not see the orders
        self = self.sudo()
        method = self.preferred_payment_method_line_id
        today = fields.Date.context_today(self)
        found = []
        for item in self.line_ids.filtered(
            lambda ln: ln.account_id.account_type == "asset_receivable"
        ).sorted(lambda ln: (ln.date_maturity or ln.date or today, ln.id)):
            ordered = item.payment_line_ids.filtered(
                lambda ln: (
                    ln.order_id.state in ("open", "generated", "uploaded")
                    and not ln.payment_ids.pan_return_id
                )
            )
            amount = item.amount_residual_currency
            if ordered:
                day = max(ordered.mapped("date"))
                amount = amount or sum(ordered.mapped("amount_currency"))
            else:
                day = method._pan_collection_date(
                    item.date_maturity, self.invoice_date or today
                )
            if amount > 0:
                found.append((day, amount))
        return found

    @api.depends(
        "state",
        "mandate_id",
        "currency_id",
        "invoice_date",
        "preferred_payment_method_line_id",
        "line_ids.date_maturity",
        "line_ids.amount_residual_currency",
    )
    def _compute_pan_collection_date(self):
        for move in self:
            move.pan_collection_date = min(
                (day for day, _amount in move._pan_collections()), default=False
            )

    def _pan_collection_texts(self):
        """The notice to the customer, in the language of the report"""
        self.ensure_one()
        mandate = self.mandate_id
        method = self.preferred_payment_method_line_id
        return [
            self.env._(
                "We will collect %(amount)s on %(day)s from your bank account "
                "%(account)s, with mandate %(mandate)s and creditor identifier "
                "%(creditor)s.",
                amount=formatLang(self.env, amount, currency_obj=self.currency_id),
                day=format_date(self.env, day),
                account=mandate.partner_bank_id.acc_number,
                mandate=mandate.unique_mandate_reference,
                creditor=method._pan_creditor_identifier() or "",
            )
            for day, amount in self._pan_collections()
        ]

    def _pan_take_direct_debit(self):
        """A credit note goes with the invoices of its customer, and an invoice whose
        mandate has ended gets the one the customer signed after that."""
        for move in self.filtered(
            lambda m: (
                m.state == "posted" and m.move_type in ("out_invoice", "out_refund")
            )
        ):
            method = move.preferred_payment_method_line_id
            if move.move_type == "out_refund" and not method:
                partner = move.commercial_partner_id.with_company(move.company_id)
                method = (
                    move.reversed_entry_id.preferred_payment_method_line_id
                    or partner.property_inbound_payment_method_line_id
                )
                if method.pan_is_direct_debit:
                    move.preferred_payment_method_line_id = method
            if not method.pan_is_direct_debit:
                continue
            if move.currency_id.name != "EUR":
                raise UserError(
                    self.env._(
                        "%(invoice)s is in %(currency)s. SEPA direct debit is in euro "
                        "only.",
                        invoice=move.display_name,
                        currency=move.currency_id.name,
                    )
                )
            if error := move._pan_renew_mandate():
                raise UserError(error)

    def _pan_renew_mandate(self):
        """Take the mandate that can be used now; why there is none, or False"""
        self.ensure_one()
        old = self.mandate_id
        refused = old and old._pan_refused()
        if old and not refused:
            return False
        new = self.partner_id.with_company(self.company_id).valid_mandate_id
        if not new:
            return refused or self.env._(
                "%(customer)s has no valid mandate, so %(invoice)s cannot be collected.",
                customer=self.commercial_partner_id.display_name,
                invoice=self.display_name,
            )
        self.mandate_id = new
        if refused:
            self.message_post(
                body=self.env._(
                    "%(why)s This is collected with mandate %(mandate)s.",
                    why=refused,
                    mandate=new.unique_mandate_reference,
                )
            )
        return False

    def create_account_payment_line(self):
        self._pan_take_direct_debit()
        return super().create_account_payment_line()
