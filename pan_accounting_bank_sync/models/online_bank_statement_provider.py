# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

import logging
from collections import Counter
from datetime import timedelta

from odoo import fields, models
from odoo.exceptions import UserError
from odoo.tools import format_date

_logger = logging.getLogger(__name__)

ONLY_ADMIN = "account.group_account_manager"
WARN_AFTER = timedelta(days=1)
RENEW_BEFORE = timedelta(days=7)
# How far back a fetch looks for transactions that came late
LATE = timedelta(days=7)


class OnlineBankStatementProvider(models.Model):
    _name = "online.bank.statement.provider"
    _inherit = ["online.bank.statement.provider", "mail.activity.mixin"]

    # The OCA lets every bookkeeper read these.
    username = fields.Char(groups=ONLY_ADMIN)
    password = fields.Char(groups=ONLY_ADMIN)
    passphrase = fields.Char(groups=ONLY_ADMIN)
    key = fields.Binary(groups=ONLY_ADMIN)
    certificate = fields.Binary(groups=ONLY_ADMIN)
    certificate_private_key = fields.Text(groups=ONLY_ADMIN)
    gocardless_token = fields.Char(groups=ONLY_ADMIN)
    gocardless_refresh_token = fields.Char(groups=ONLY_ADMIN)

    pan_date_from = fields.Date(string="Transactions From")
    pan_error = fields.Text(string="Last Error", readonly=True, copy=False)
    pan_failed_since = fields.Datetime(readonly=True, copy=False)

    # --- Fetch -----------------------------------------------------------------------

    def _pull(self, date_since, date_until):
        """One bank that fails does not stop the others, and the transactions are matched
        after they are safely in. With the credentials, that the user cannot see."""
        if self.env.context.get("account_statement_online_import_debug"):
            return super()._pull(date_since, date_until)
        self = self.sudo().with_context(pan_match_later=True)
        if not self.env.context.get("scheduled"):
            self.lock_for_update(allow_referencing=True)
            return super()._pull(date_since, date_until)
        for provider in self:
            try:
                with self.env.cr.savepoint():
                    if not provider.try_lock_for_update(allow_referencing=True):
                        continue
                    super(OnlineBankStatementProvider, provider)._pull(
                        date_since, date_until
                    )
                    if provider.service == "ponto":
                        provider._schedule_next_run()
            except Exception as error:
                self.env.invalidate_all()
                provider._log_provider_exception(error, date_since, date_until)
                provider._schedule_next_run(failed_since=date_since)
        return []

    def _pan_fetch(self):
        """What came since the last time, now. Returns how many."""
        Line = self.env["account.bank.statement.line"]
        count = 0
        for provider in self.sudo():
            mine = [("journal_id", "=", provider.journal_id.id)]
            before = Line.sudo().search_count(mine)
            now = fields.Datetime.now()
            since = min(
                now - LATE,
                (provider.last_successful_run or now) - LATE,
            )
            if provider.pan_date_from:
                first = fields.Datetime.to_datetime(provider.pan_date_from)
                since = max(first, since) if provider.last_successful_run else first
            # Ponto writes the local time, and the last hours are not to be missed
            until = now + timedelta(days=1) if provider.service == "ponto" else now
            provider._pull(min(since, now), until)
            provider.last_successful_run = now
            provider._pan_succeeded()
            count += Line.sudo().search_count(mine) - before
        return count

    def _schedule_next_run(self, failed_since=None):
        result = super()._schedule_next_run(failed_since=failed_since)
        if not failed_since:
            self._pan_succeeded()
        return result

    # --- What is told -----------------------------------------------------------------

    def _log_provider_exception(self, exception, since, until):
        """Once, and not again every hour. After a day somebody gets a to-do."""
        self.ensure_one()
        _logger.warning("Bank connection %s failed", self.name, exc_info=exception)
        text, now = str(exception) or type(exception).__name__, fields.Datetime.now()
        if text != self.pan_error:
            self.message_post(body=text)
        self.write(
            {"pan_error": text, "pan_failed_since": self.pan_failed_since or now}
        )
        if now - self.pan_failed_since >= WARN_AFTER:
            self._pan_ask_attention(
                self.env._(
                    "No transactions of %(journal)s since %(day)s",
                    journal=self.journal_id.display_name,
                    day=format_date(self.env, self.pan_failed_since),
                )
            )

    def _pan_succeeded(self):
        for provider in self.filtered("pan_failed_since"):
            provider.write({"pan_error": False, "pan_failed_since": False})
            provider._pan_activities().unlink()
        for provider in self.filtered("gocardless_requisition_expiration"):
            until = provider.gocardless_requisition_expiration
            if until - RENEW_BEFORE < fields.Datetime.now():
                provider._pan_ask_attention(
                    self.env._(
                        "Renew the connection of %(journal)s before %(day)s",
                        journal=provider.journal_id.display_name,
                        day=format_date(self.env, until),
                    )
                )

    def _pan_activities(self):
        kind = self.env.ref("mail.mail_activity_data_todo", raise_if_not_found=False)
        return self.sudo().activity_ids.filtered(
            lambda activity: activity.automated and activity.activity_type_id == kind
        )

    def _pan_ask_attention(self, summary):
        self.ensure_one()
        user = self.create_uid
        if not user.active or not user.has_group(ONLY_ADMIN):
            group = self.env.ref(ONLY_ADMIN)
            user = group.sudo().all_user_ids.filtered(
                lambda user: user.active and self.company_id in user.company_ids
            )[:1]
        if user and not self._pan_activities():
            self.activity_schedule(
                "mail.mail_activity_data_todo",
                summary=summary,
                user_id=user.id,
                automated=True,
            )

    # --- Which transactions ------------------------------------------------------------

    def _get_statement_filtered_lines(self, unfiltered, values, since, until):
        """Not before the first day, and not again when the bank gives a transaction
        another id, as after a new consent."""
        lines = super()._get_statement_filtered_lines(unfiltered, values, since, until)
        first = self.pan_date_from
        if first:
            lines = [
                line for line in lines if fields.Date.to_date(line["date"]) >= first
            ]
        if not lines or not (
            self.service == "gocardless" or self.env.context.get("pan_whole_period")
        ):
            return lines

        def facts(line):
            return (
                fields.Date.to_date(line["date"]),
                round(float(line["amount"]), 2),
                line.get("payment_ref") or line.get("ref") or "",
                line.get("account_number") or "",
            )

        booked = Counter(
            facts(item)
            for item in self.env["account.bank.statement.line"].search_read(
                [
                    ("journal_id", "=", self.journal_id.id),
                    ("date", "in", list({facts(line)[0] for line in lines})),
                ],
                ["date", "amount", "payment_ref", "ref", "account_number"],
            )
        )
        given, left = Counter(facts(line) for line in unfiltered), []
        for line in lines:
            if given[facts(line)] > booked[facts(line)]:
                booked[facts(line)] += 1
                left.append(line)
        return left

    # --- Ponto -------------------------------------------------------------------------

    def _ponto_pull(self, date_since, date_until):
        # The OCA writes the new last one before it stores the transactions.
        last = self.env.context.get("scheduled") and self.ponto_last_identifier
        return super(
            OnlineBankStatementProvider, self.with_context(pan_last_identifier=last)
        )._ponto_pull(date_since, date_until)

    def _ponto_store_lines(self, lines):
        whole = not self._pan_ponto_continues(lines)
        return super(
            OnlineBankStatementProvider, self.with_context(pan_whole_period=whole)
        )._ponto_store_lines(lines)

    def _pan_ponto_continues(self, lines):
        """Do these come right after the last one we have? If Ponto does not know that one
        any more, it gave everything it has."""
        last = self.env.context.get("pan_last_identifier")
        if not last:
            return False
        ponto = self.env["ponto.interface"]
        access = ponto._login(self.username, self.password)
        ponto._set_access_account(access, self.account_number)
        following = ponto._get_transactions(access, lines[-1]["id"])
        return bool(following) and following[0]["id"] == last

    def _ponto_get_transaction_vals(self, transaction):
        """The time is local already. The OCA would convert it once more, and a payment
        late in the evening would be of the next day."""
        vals = super()._ponto_get_transaction_vals(transaction)
        vals["date"] = vals["date"].replace(hour=10, minute=0, second=0, microsecond=0)
        return vals

    # --- GoCardless ----------------------------------------------------------------------

    def _gocardless_obtain_statement_data(self, date_since, date_until):
        """The OCA goes on as if there was nothing, and never comes back for these days."""
        if not self.gocardless_account_id:
            raise UserError(self.env._("Choose the bank first."))
        expiration = self.gocardless_requisition_expiration
        if not expiration or expiration <= fields.Datetime.now():
            raise UserError(self.env._("The consent of the bank ended. Renew it."))
        return super()._gocardless_obtain_statement_data(date_since, date_until)

    def _gocardless_request_transactions(self, date_since, date_until):
        data = super()._gocardless_request_transactions(date_since, date_until)
        if "transactions" not in data:
            raise UserError(self.env._("The bank gave no answer."))
        return data

    def _gocardless_finish_requisition(self, dry=False):
        """The OCA calls this from a public page, for whatever has the reference in the
        address: an empty one is of every connection that has none."""
        if any(
            provider.service != "gocardless" or not provider.gocardless_requisition_id
            for provider in self
        ):
            return False
        done = super()._gocardless_finish_requisition(dry=dry)
        if done:
            first = self.pan_date_from and fields.Datetime.to_datetime(
                self.pan_date_from
            )
            now = fields.Datetime.now()
            vals = {"next_run": now}
            if not self.last_successful_run and first:
                vals["last_successful_run"] = min(first, now)
            self.sudo().write(vals)
            self._pan_activities().unlink()
            cron = "account_statement_import_online.ir_cron_account_pull_online_bank_statements"
            if cron := self.env.ref(cron, raise_if_not_found=False):
                cron.sudo()._trigger()
        return done
