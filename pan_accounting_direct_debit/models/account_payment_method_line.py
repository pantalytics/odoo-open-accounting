# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from datetime import timedelta

from dateutil.easter import easter

from odoo import api, fields, models
from odoo.exceptions import RedirectWarning, UserError, ValidationError

from .res_company import with_plain_identifier


def is_bank_day(day):
    """Whether the banks settle in euro (the TARGET calendar)"""
    sunday = easter(day.year)
    closed = {(1, 1), (5, 1), (12, 25), (12, 26)}
    return (
        day.weekday() < 5
        and (day.month, day.day) not in closed
        and day not in (sunday - timedelta(days=2), sunday + timedelta(days=1))
    )


def bank_day(day, after=0):
    """The day itself or the first bank day after it, and so many bank days on"""
    while not is_bank_day(day):
        day += timedelta(days=1)
    for _ in range(after):
        day += timedelta(days=1)
        while not is_bank_day(day):
            day += timedelta(days=1)
    return day


class AccountPaymentMethodLine(models.Model):
    _inherit = "account.payment.method.line"

    pan_lead_days = fields.Integer(
        string="Bank Days Before Collection",
        default=2,
        help="How many bank days before the collection date the bank wants the file.",
    )
    pan_notice_days = fields.Integer(
        string="Notice to the Customer (Days)",
        default=14,
        help="The invoice tells the customer when the amount is collected. That is 14 "
        "days before the collection, unless you agreed on fewer days.",
    )
    pan_is_direct_debit = fields.Boolean(compute="_compute_pan_is_direct_debit")

    _pan_days_positive = models.Constraint(
        "CHECK(pan_lead_days >= 0 AND pan_notice_days >= 0)",
        "The number of days cannot be negative.",
    )

    @api.depends("payment_method_id.code", "payment_method_id.payment_type")
    def _compute_pan_is_direct_debit(self):
        for line in self:
            line.pan_is_direct_debit = line.payment_method_id.code == (
                "sepa_direct_debit"
            )

    @api.model_create_multi
    def create(self, vals_list):
        return super().create([with_plain_identifier(vals) for vals in vals_list])

    def write(self, vals):
        return super().write(with_plain_identifier(vals))

    @api.constrains("payment_account_id", "payment_method_id")
    def _pan_check_account(self):
        """Collections in one amount are matched per payment, so each keeps its item"""
        for line in self:
            account = line.payment_account_id
            if line.pan_is_direct_debit and account and not account.reconcile:
                raise ValidationError(
                    self.env._(
                        "%(account)s cannot be used for collections: it does not allow "
                        "reconciliation.",
                        account=account.display_name,
                    )
                )

    def _pan_creditor_identifier(self):
        self.ensure_one()
        return self.sepa_creditor_identifier or self.company_id.sepa_creditor_identifier

    def _pan_ready_to_collect(self):
        """Ask for what is missing before anything is confirmed, not when the file is
        made. And a collection always has an entry: the invoice is off the open items
        when the file is sent, and the one amount of the bank is matched with the
        payments in it."""
        self.ensure_one()
        if not self._pan_creditor_identifier():
            if not self.env["res.config.settings"].has_access("create"):
                raise UserError(
                    self.env._(
                        "The SEPA creditor identifier of %s is not filled in. Your bank "
                        "gives it to you with the direct debit contract. Ask an "
                        "administrator to fill it in in the settings of Accounting.",
                        self.company_id.display_name,
                    )
                )
            raise RedirectWarning(
                self.env._(
                    "Fill in the SEPA creditor identifier of %s first. Your bank gives "
                    "it to you with the direct debit contract.",
                    self.company_id.display_name,
                ),
                self.env.ref("account.action_account_config").id,
                self.env._("Go to Settings"),
            )
        journal = self.journal_id
        if (journal.currency_id or journal.company_id.currency_id).name != "EUR":
            raise UserError(
                self.env._(
                    "SEPA direct debit is in euro only. %s is not.",
                    journal.display_name,
                )
            )
        if not self.payment_account_id:
            self.sudo().payment_account_id = self._pan_outstanding_account()

    def _pan_outstanding_account(self):
        self.ensure_one()
        payment = self.env["account.payment"].with_company(self.company_id)
        return payment.new({"company_id": self.company_id.id})._get_outstanding_account(
            "inbound"
        )

    def _pan_collection_date(self, due, invoiced=None, today=None):
        """When the bank can take the money at the earliest, and not before it is due or
        before the customer had the time to see it coming."""
        self.ensure_one()
        today = today or fields.Date.context_today(self)
        first = bank_day(today, after=self.pan_lead_days)
        told = (invoiced or today) + timedelta(days=self.pan_notice_days)
        return bank_day(max(first, due or first, told if invoiced else first))
