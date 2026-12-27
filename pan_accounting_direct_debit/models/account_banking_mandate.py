# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

import logging

from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools.misc import format_date

_logger = logging.getLogger(__name__)

MONTHS_WITHOUT_USE = 36
REFERENCE_SIZE = 35
# Another one of these is another mandate: the customer signs again
SIGNED = ("unique_mandate_reference", "format", "type", "partner_id", "company_id")


class AccountBankingMandate(models.Model):
    _inherit = "account.banking.mandate"

    pan_collected = fields.Boolean(
        string="First Collection Done",
        copy=False,
        help="The next collection is sent to the bank as a recurring one, not as the "
        "first.",
    )
    pan_end_date = fields.Date(string="End Date", copy=False, tracking=55)
    pan_account_changed = fields.Boolean(
        string="Bank Account Changed",
        copy=False,
        help="The next collection tells the bank that the mandate has another bank "
        "account now.",
    )
    pan_reason = fields.Char(string="Reason", copy=False, readonly=True, tracking=65)

    @api.model_create_multi
    def create(self, vals_list):
        """What another system knows of a mandate is taken as it is: its reference, its
        state and its last collection. Then the first one was done."""
        for vals in vals_list:
            self._pan_check_reference(vals)
            if vals.get("last_debit_date"):
                vals.setdefault("pan_collected", True)
        return super().create(vals_list)

    @api.model
    def _pan_check_reference(self, vals):
        """Odoo cuts off a longer one without a word, and the bank knows it in full"""
        reference = vals.get("unique_mandate_reference") or ""
        if len(reference) > REFERENCE_SIZE:
            raise ValidationError(
                self.env._(
                    "Mandate reference %(reference)s is longer than %(size)s characters.",
                    reference=reference,
                    size=REFERENCE_SIZE,
                )
            )

    def copy_data(self, default=None):
        """A copy is not signed yet, and nothing was collected with it"""
        clean = {
            "state": "draft",
            "signature_date": False,
            "scan": False,
            "last_debit_date": False,
        }
        return super().copy_data({**clean, **(default or {})})

    def write(self, vals):
        self._pan_check_reference(vals)
        locked = [name for name in SIGNED if name in vals]
        bank = "partner_bank_id" in vals
        moved = self.browse()
        for mandate in self if locked or bank else ():
            changed = any(
                vals[name]
                != (mandate[name].id if name.endswith("_id") else mandate[name])
                for name in locked
            )
            other_account = (
                bank and vals["partner_bank_id"] != mandate.partner_bank_id.id
            )
            if not (changed or other_account):
                continue
            busy = mandate._pan_orders_at_the_bank()
            if busy:
                raise UserError(
                    self.env._(
                        "Mandate %(mandate)s is in collection order %(orders)s. Finish or "
                        "cancel that first.",
                        mandate=mandate.display_name,
                        orders=", ".join(busy.mapped("name")),
                    )
                )
            if changed and mandate._pan_was_collected():
                raise UserError(
                    self.env._(
                        "There was a collection with mandate %s already. Its reference, "
                        "scheme, type and customer cannot change any more: make a new "
                        "mandate.",
                        mandate.display_name,
                    )
                )
            if other_account and mandate._pan_was_collected():
                moved |= mandate
        result = super().write(vals)
        if moved:
            super(AccountBankingMandate, moved).write({"pan_account_changed": True})
        if bank:
            for line in self.payment_line_ids.filtered(
                lambda ln: ln.order_id.state == "draft"
            ):
                line.partner_bank_id = line.mandate_id.partner_bank_id
        return result

    def _pan_was_collected(self):
        self.ensure_one()
        return bool(self.pan_collected or self.last_debit_date)

    def _pan_orders_at_the_bank(self):
        """Orders whose payments were made with what the mandate says now"""
        return self.sudo().payment_line_ids.order_id.filtered(
            lambda order: order.state in ("open", "generated")
        )

    def _pan_last_day(self):
        """The last day that it can be used, or nothing. When it is not known when the
        last collection was, it does not expire by itself."""
        self.ensure_one()
        since = self.last_debit_date or (not self.pan_collected and self.signature_date)
        days = [
            day
            for day in (
                self.pan_end_date,
                since and since + relativedelta(months=MONTHS_WITHOUT_USE),
            )
            if day
        ]
        return min(days, default=False)

    def _pan_refused(self, day=None):
        """Why nothing can be collected with it on that day, or False"""
        self.ensure_one()
        names = {
            "mandate": self.unique_mandate_reference,
            "customer": self.partner_id.display_name,
        }
        if self.state == "cancel":
            return self.env._(
                "Mandate %(mandate)s of %(customer)s is revoked.", **names
            )
        if self.state == "expired":
            return self.env._(
                "Mandate %(mandate)s of %(customer)s has expired.", **names
            )
        if self.state not in ("valid", "final"):
            return self.env._(
                "Mandate %(mandate)s of %(customer)s is not validated.", **names
            )
        if self.type == "oneoff" and self._pan_was_collected():
            return self.env._(
                "Mandate %(mandate)s of %(customer)s was for one collection, and that is "
                "done.",
                **names,
            )
        last = self._pan_last_day()
        if last and last < (day or fields.Date.context_today(self)):
            return self.env._(
                "Mandate %(mandate)s of %(customer)s can be used until %(day)s.",
                day=format_date(self.env, last),
                **names,
            )
        if not self.partner_bank_id.active:
            return self.env._(
                "The bank account of mandate %(mandate)s of %(customer)s is archived.",
                **names,
            )
        return False

    def validate(self):
        """The customer signed: collect the next invoices, unless something else was
        agreed."""
        result = super().validate()
        for mandate in self:
            partner = mandate.partner_id.with_company(mandate.company_id)
            if partner.property_inbound_payment_method_line_id:
                continue
            method = mandate._pan_methods()[:1]
            if method:
                partner.sudo().property_inbound_payment_method_line_id = method
        return result

    def back2draft(self):
        result = super().back2draft()
        self.pan_reason = False
        return result

    def _sdd_mandate_set_state_to_expired(self):
        """OCA goes by the last collection or else by the signature. A mandate can also
        have an end date, and one that came from another system may not know when its last
        collection was. One that is at the bank now is in use."""
        today = fields.Date.context_today(self)
        for mandate in self.search(
            [
                ("format", "in", ("sepa_core", "sepa_b2b")),
                ("state", "in", ("valid", "final")),
            ]
        ):
            last = mandate._pan_last_day()
            if not last or last >= today or mandate._pan_orders_at_the_bank():
                continue
            mandate.state = "expired"
            mandate.message_post(
                body=self.env._("Could be used until %s.", format_date(self.env, last))
            )
            _logger.info("SEPA mandate %s expired", mandate.id)

    @api.ondelete(at_uninstall=False)
    def _pan_unlink_unused(self):
        for mandate in self:
            if mandate._pan_was_collected() or mandate.payment_line_ids:
                raise UserError(
                    self.env._(
                        "Mandate %s was used for a collection. Cancel it instead.",
                        mandate.display_name,
                    )
                )

    def _pan_memory(self):
        """What a collection changes, to put it back when it did not happen"""
        self.ensure_one()
        return {
            "last_debit_date": self.last_debit_date
            and fields.Date.to_string(self.last_debit_date),
            "state": self.state,
            "pan_collected": self.pan_collected,
            "pan_account_changed": self.pan_account_changed,
        }

    def _pan_methods(self):
        return self.env["account.payment.method.line"].search(
            [
                ("company_id", "=", self.company_id.id),
                ("payment_method_id.code", "=", "sepa_direct_debit"),
                ("journal_id.active", "=", True),
            ]
        )

    def _pan_creditor_identifier(self):
        """On the form the customer signs: that of the bank that will collect"""
        self.ensure_one()
        method = self._pan_methods()
        partner = self.partner_id.with_company(self.company_id)
        line = partner.property_inbound_payment_method_line_id & method or method[:1]
        return (
            line._pan_creditor_identifier()
            if line
            else self.company_id.sepa_creditor_identifier
        )
