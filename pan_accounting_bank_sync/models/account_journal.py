# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

import requests

from odoo import fields, models
from odoo.exceptions import UserError
from odoo.tools import format_datetime


class AccountJournal(models.Model):
    _inherit = "account.journal"

    def _get_journal_dashboard_data_batched(self):
        data = super()._get_journal_dashboard_data_batched()
        for journal in self.filtered(lambda journal: journal.type == "bank"):
            provider = journal.sudo().online_bank_statement_provider_id
            data[journal.id].update(
                {
                    "pan_connected": bool(provider.active),
                    "pan_failed": bool(provider.pan_failed_since),
                    "pan_fetched": provider.last_successful_run
                    and format_datetime(
                        self.env, provider.last_successful_run, dt_format="short"
                    ),
                }
            )
        return data

    def action_pan_connect(self):
        self.ensure_one()
        return {
            **self.env["ir.actions.act_window"]._for_xml_id(
                "pan_accounting_bank_sync.pan_bank_connect_action"
            ),
            "context": {"default_journal_id": self.id},
        }

    def action_pan_fetch(self):
        self.ensure_one()
        self.check_access("read")
        self.env["online.bank.statement.provider"].check_access("read")
        try:
            count = self.online_bank_statement_provider_id._pan_fetch()
        except requests.RequestException as error:
            raise UserError(
                self.env._("The bank service cannot be reached. Try again later.")
            ) from error
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "type": "success",
                "message": self.env._("New transactions: %s", count),
                "next": {"type": "ir.actions.client", "tag": "soft_reload"},
            },
        }

    def action_pan_connection(self):
        self.ensure_one()
        return self.action_open_online_bank_statement_provider()

    def _pan_first_day_to_fetch(self):
        """After what is there: no transaction comes twice. With nothing there, what a bank
        gives without asking again: 90 days."""
        self.ensure_one()
        last = self.env["account.bank.statement.line"].search(
            [("journal_id", "=", self.id)], order="date desc", limit=1
        )
        lock = self.company_id._get_user_fiscal_lock_date(self)
        if last:
            first = fields.Date.add(last.date, days=1)
        else:
            first = fields.Date.subtract(fields.Date.context_today(self), days=90)
        return max(first, fields.Date.add(lock, days=1))
