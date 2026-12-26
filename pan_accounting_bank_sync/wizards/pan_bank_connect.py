# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

import logging

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools import format_date

from ..models.online_bank_statement_provider import ODD_ANSWER

_logger = logging.getLogger(__name__)


class PanBankConnect(models.TransientModel):
    _name = "pan.bank.connect"
    _description = "Connect a bank account"

    company_id = fields.Many2one("res.company", default=lambda self: self.env.company)
    journal_id = fields.Many2one(
        "account.journal",
        string="Bank Journal",
        domain="[('type', '=', 'bank'), ('company_id', '=', company_id), "
        "('online_bank_statement_provider_id', '=', False)]",
        required=True,
        ondelete="cascade",
    )
    has_account = fields.Boolean(compute="_compute_has_account")
    acc_number = fields.Char(
        string="Account Number",
        compute="_compute_acc_number",
        store=True,
        readonly=False,
    )
    service = fields.Selection(
        [("ponto", "Ponto"), ("gocardless", "GoCardless")],
        string="Connect Through",
        default="ponto",
        required=True,
    )
    other_id = fields.Many2one(
        "online.bank.statement.provider", compute="_compute_other_id"
    )
    client = fields.Char(string="Client ID")
    secret = fields.Char(string="Client Secret")
    date_from = fields.Date(
        string="Transactions From",
        compute="_compute_date_from",
        store=True,
        readonly=False,
        precompute=True,
        required=True,
    )

    @api.depends("journal_id")
    def _compute_acc_number(self):
        for wizard in self:
            account = wizard.journal_id.bank_account_id
            wizard.acc_number = account.acc_number or wizard.acc_number

    @api.depends("journal_id")
    def _compute_has_account(self):
        for wizard in self:
            wizard.has_account = bool(wizard.journal_id.bank_account_id)

    @api.depends("journal_id")
    def _compute_date_from(self):
        for wizard in self:
            wizard.date_from = (
                wizard.journal_id and wizard.journal_id._pan_first_day_to_fetch()
            )

    @api.depends("journal_id", "service")
    def _compute_other_id(self):
        """A second account of the same company uses the same client"""
        for wizard in self:
            wizard.other_id = self.env["online.bank.statement.provider"].search(
                [
                    ("company_id", "=", wizard.journal_id.company_id.id),
                    ("service", "=", wizard.service),
                    ("username", "!=", False),
                    ("password", "!=", False),
                ],
                limit=1,
            )

    def action_connect(self):
        self.ensure_one()
        journal = self.journal_id
        client, secret = (self.client or "").strip(), (self.secret or "").strip()
        if not client and not secret:
            client, secret = self.other_id.username, self.other_id.password
        if not (client and secret):
            raise UserError(self.env._("Fill in the client ID and the client secret."))
        if not journal.bank_account_id:
            if not self.acc_number:
                raise UserError(self.env._("Fill in the account number."))
            journal.set_bank_account(self.acc_number)
        first = journal.company_id._get_user_fiscal_lock_date(journal)
        if self.date_from <= first:
            raise UserError(
                self.env._(
                    "The books are locked up to %s. Take a later day.",
                    format_date(self.env, first),
                )
            )
        Provider = self.env["online.bank.statement.provider"].with_context(
            active_test=False
        )
        provider = Provider.search([("journal_id", "=", journal.id)], limit=1)
        if provider.active:
            raise UserError(
                self.env._("%s has a connection already.", journal.display_name)
            )
        # One that was archived is used again, with its history.
        vals = {
            "journal_id": journal.id,
            "active": True,
            "service": self.service,
            "username": client,
            "password": secret,
            "pan_date_from": self.date_from,
            "create_statement": False,
            "interval_type": "hours",
            # GoCardless answers four times a day, and once per period that is asked
            "interval_number": 8 if self.service == "gocardless" else 6,
            "statement_creation_mode": (
                "monthly" if self.service == "gocardless" else "daily"
            ),
            "gocardless_date_type": "bookingDate",
        }
        if provider:
            provider.write(
                {
                    **vals,
                    "last_successful_run": False,
                    "next_run": fields.Datetime.now(),
                    "gocardless_requisition_expiration": False,
                    "gocardless_account_id": False,
                }
            )
            journal.online_bank_statement_provider_id = provider
        else:
            provider = Provider.create(vals)
        provider = provider.with_env(self.env)
        self.write({"client": False, "secret": False})
        try:
            return getattr(self, f"_connect_{self.service}")(provider)
        except ODD_ANSWER as error:
            _logger.warning("%s is not connected", journal.name, exc_info=True)
            raise UserError(
                self.env._("The bank service cannot be reached. Try again later.")
            ) from error

    def _connect_ponto(self, provider):
        try:
            self.env["ponto.interface"]._login(
                provider.sudo().username, provider.sudo().password
            )
        except UserError as error:
            _logger.info("Ponto refuses the client of %s", self.journal_id.name)
            if "status code 4" not in str(error):
                raise
            raise UserError(
                self.env._("Ponto does not accept this client ID and secret.")
            ) from error
        provider._pan_fetch()
        provider.next_run = fields.Datetime.add(
            fields.Datetime.now(), hours=provider.interval_number
        )
        action = "pan_accounting.action_bank_transactions"
        if not self.env.ref(action, raise_if_not_found=False):
            return {"type": "ir.actions.act_window_close"}
        return {
            **self.env["ir.actions.act_window"]._for_xml_id(action),
            "domain": [("journal_id", "=", self.journal_id.id)],
        }

    def _connect_gocardless(self, provider):
        if not provider._gocardless_get_token():
            raise UserError(
                self.env._("GoCardless does not accept this client ID and secret.")
            )
        return provider.action_select_gocardless_bank()
