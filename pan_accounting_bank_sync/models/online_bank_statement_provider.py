# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

import logging
from collections import Counter, defaultdict
from datetime import timedelta
from difflib import SequenceMatcher
from uuid import uuid4

import psycopg2
import requests

from odoo import fields, models
from odoo.exceptions import UserError
from odoo.tools import format_date

from odoo.addons.pan_accounting.locking import CONFLICT, take_free, try_again

_logger = logging.getLogger(__name__)

ONLY_ADMIN = "account.group_account_manager"
WARN_AFTER = timedelta(days=1)
RENEW_BEFORE = timedelta(days=7)
# How far back a fetch looks for transactions that came late
LATE = timedelta(days=7)
# What an answer that is not what the service promises ends in
ODD_ANSWER = (
    requests.RequestException,
    ValueError,
    KeyError,
    TypeError,
    AttributeError,
)
NO_ANSWER = (*ODD_ANSWER, UserError)
# Best first
GOCARDLESS_IDS = ("transactionId", "internalTransactionId", "entryReference")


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
    pan_currency = fields.Char(readonly=True, copy=False)
    # The consent that works, while another one is asked for
    pan_requisition_id = fields.Char(readonly=True, copy=False)
    pan_requisition_ref = fields.Char(readonly=True, copy=False)

    # --- Fetch -----------------------------------------------------------------------

    def _pull(self, date_since, date_until):
        """One bank that fails does not stop the others, and the transactions are matched
        after they are safely in. With the credentials, that the user cannot see."""
        if self.env.context.get("account_statement_online_import_debug"):
            return super()._pull(date_since, date_until)
        self = self.sudo().with_context(pan_match_later=True)
        if not self.env.context.get("scheduled"):
            if len(self.try_lock_for_update(allow_referencing=True)) < len(self):
                raise UserError(
                    self.env._(
                        "The transactions of this bank are being fetched already. Try "
                        "again in a minute."
                    )
                )
            if not self.env.context.get("pan_fetch"):
                self = self.with_context(
                    pan_asked=[
                        fields.Datetime.context_timestamp(self, day).date()
                        for day in (date_since, date_until - timedelta(seconds=1))
                    ]
                )
            return super()._pull(date_since, date_until)
        for provider in self:
            try:
                with self.env.cr.savepoint():
                    if not take_free(provider):
                        try_again(self.env)
                        continue
                    super(OnlineBankStatementProvider, provider)._pull(
                        provider._pan_since(date_since), date_until
                    )
                    if provider.service == "ponto":
                        provider._schedule_next_run()
            except CONFLICT:  # nothing is wrong with the bank
                self.env.invalidate_all()
                try_again(self.env)
            except Exception as error:
                self.env.invalidate_all()
                provider._log_provider_exception(error, date_since, date_until)
                provider._schedule_next_run(failed_since=date_since)
        return []

    def _adjust_schedule(self):
        """OCA writes the next run before it fetches. Somebody has this one open: then
        _pull leaves it out too, and the other banks go on."""
        if self.env.context.get("scheduled") and not take_free(self):
            return None
        return super()._adjust_schedule()

    def _pan_since(self, since):
        """GoCardless is asked for whole months. What the bank books late in the month
        before comes with the first run of the day: it answers four times a day only."""
        self.ensure_one()
        last = self.last_successful_run
        if self.service != "gocardless" or (
            last and last.date() == fields.Date.today()
        ):
            return since
        first = self.pan_date_from
        earlier = since - LATE
        if first:
            earlier = max(earlier, fields.Datetime.to_datetime(first))
        return min(since, earlier)

    def _pan_check_currency(self, code):
        """Without this a dollar would be booked as a euro."""
        journal = self.journal_id
        currency = journal.currency_id or journal.company_id.currency_id
        if code and code != currency.name:
            raise UserError(
                self.env._(
                    "This account is in %(currency)s. Set the currency of %(journal)s "
                    "to %(currency)s.",
                    currency=code,
                    journal=journal.display_name,
                )
            )

    def write(self, vals):
        """What was given for the old client is of no use for the new one"""
        if {"username", "password"} & set(vals):
            vals = {
                "gocardless_token": False,
                "gocardless_token_expiration": False,
                "gocardless_refresh_token": False,
                "gocardless_refresh_expiration": False,
                **vals,
            }
        return super().write(vals)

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
            provider.with_context(pan_fetch=True)._pull(min(since, now), until)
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
        if isinstance(exception, psycopg2.Error):
            text = self.env._("The transactions could not be booked.")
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
        """Not before the first day, and not again: not when the bank gives a transaction
        another id, as after a new consent, and not when somebody changed or deleted it.
        Each transaction of the bank is one `pan.bank.transaction`: found by its id, else
        by what it says, else by a line that was there from a file."""
        if self.service not in ("gocardless", "ponto"):
            return super()._get_statement_filtered_lines(
                unfiltered, values, since, until
            )
        ids, originals = {}, {}
        for line in unfiltered:
            ids[id(line)] = self._pan_full_id(line.get("unique_import_id"))
            originals[id(line)] = line.pop("pan_amount", None)
        lines = super()._get_statement_filtered_lines(unfiltered, values, since, until)
        first = self.pan_date_from
        if first:
            lines = [
                line for line in lines if fields.Date.to_date(line["date"]) >= first
            ]
        Seen, Line = self._pan_seen(), self.env["account.bank.statement.line"].sudo()
        mine = [("journal_id", "=", self.journal_id.id)]
        days = {fields.Date.to_date(line["date"]) for line in lines}
        by_id = [("unique_import_id", "in", list(ids.values()))]
        seen = Seen.search([*mine, *by_id])
        others = Seen.search([*mine, ("date", "in", list(days))]) - seen
        if asked := self.env.context.get("pan_asked"):
            # Somebody asks for these days: what was deleted may come back
            gone = (seen | others).filtered(
                lambda item: not item.line_id and asked[0] <= item.date <= asked[1]
            )
            seen, others = seen - gone, others - gone
            gone.unlink()
        known = set(seen.mapped("unique_import_id"))
        clean = self.journal_id._sanitize_bank_account_number

        def vals(line, booked=None):
            amount = originals[id(line)]
            return {
                "journal_id": self.journal_id.id,
                "unique_import_id": ids[id(line)],
                "line_id": booked and booked.id,
                "date": fields.Date.to_date(line["date"]),
                "amount": line["amount"] if amount is None else amount,
                "payment_ref": line.get("payment_ref") or line.get("ref"),
                "account_number": clean(line.get("account_number") or ""),
            }

        def facts(item, amount=None):
            return (
                item["date"],
                round(float(item["amount"] if amount is None else amount), 2),
                item["payment_ref"] or "",
                clean(item["account_number"] or "") or "",
            )

        def take(line, record):
            """The bank gives this one another id"""
            record.unique_import_id = ids[id(line)]
            # The OCA looks at the id in the books
            record.line_id.unique_import_id = ids[id(line)]

        def match(lines, records, key, record_key):
            """The lines and the records that are left"""
            pool, left = defaultdict(list), []
            for record in records:
                pool[record_key(record)].append(record)
            for line in lines:
                if not (found := pool[key(line)]):
                    left.append(line)
                    continue
                record = found.pop(0)
                if record._name == Seen._name:
                    take(line, record)
                else:
                    new.append(vals(line, record))
            rest = [record.id for found in pool.values() for record in found]
            return left, records.browse(rest)

        # The bank can move it to another day, or give it another text
        kept = {item.unique_import_id: item for item in seen}
        for line in unfiltered:
            if item := kept.get(ids[id(line)]):
                now = vals(line)
                if facts(now) != facts(item):
                    item.write(
                        {
                            name: now[name]
                            for name in (
                                "date",
                                "amount",
                                "payment_ref",
                                "account_number",
                            )
                        }
                    )

        # Booked under this id before it was kept here
        there = Line.search([*mine, *by_id])
        there = {line.unique_import_id: line for line in there}
        new = [
            vals(line, there[ids[id(line)]])
            for line in unfiltered
            if ids[id(line)] in there and ids[id(line)] not in known
        ]
        left = [
            line
            for line in lines
            if ids[id(line)] not in known and ids[id(line)] not in there
        ]
        left, others = match(left, others, lambda line: facts(vals(line)), facts)
        # The bank gives all of a day. What it had and does not give now has another text:
        # the one that looks most like it. Not one that was deleted: that would hide a
        # payment, and nobody would know.
        pool, pairs = defaultdict(list), []
        for record in others.filtered("line_id"):
            pool[facts(record)[:2]].append((facts(record), record))
        for number, line in enumerate(left):
            ours = facts(vals(line))
            for theirs, record in pool[ours[:2]]:
                alike = SequenceMatcher(None, ours[2], theirs[2]).ratio()
                same = bool(ours[3]) and ours[3] == theirs[3]
                pairs.append((same, alike, -number, record))
        found, taken = set(), others.browse()
        for _same, _alike, number, record in sorted(
            pairs, key=lambda pair: pair[:3], reverse=True
        ):
            if number not in found and record not in taken:
                take(left[-number], record)
                found.add(number)
                taken |= record
        left = [line for number, line in enumerate(left) if -number not in found]
        # The rest that is booked on these days is from a file
        booked = Line.search([*mine, ("date", "in", list(days))])
        booked -= Seen.search([("line_id", "in", booked.ids)]).line_id
        booked = booked.filtered(lambda line: line.unique_import_id not in there)
        left, booked = match(
            left, booked, lambda line: facts(vals(line), line["amount"]), facts
        )
        # A part of the first day can be there with other texts
        start = [line for line in left if fields.Date.to_date(line["date"]) == first]
        rest = [line for line in left if fields.Date.to_date(line["date"]) != first]
        on_first = lambda item: item.date == first  # noqa: E731
        start, _booked = match(
            start,
            booked.filtered(on_first),
            lambda line: round(float(line["amount"]), 2),
            lambda item: facts(item)[1],
        )
        left = [*start, *rest]
        Seen.create([*new, *map(vals, left)])
        return left

    def _pan_full_id(self, unique_import_id):
        """As the OCA writes it on the bank transaction"""
        vals = {"unique_import_id": unique_import_id}
        self.journal_id._statement_line_import_update_unique_import_id(
            vals, self.account_number
        )
        return vals["unique_import_id"]

    def _pan_seen(self):
        return self.env["pan.bank.transaction"].sudo()

    # --- Ponto -------------------------------------------------------------------------

    def _ponto_pull(self, date_since, date_until):
        """The OCA stops at the last transaction it has. One that Ponto gets later, with an
        earlier date, stands behind it and would never come. Without that mark it reads
        back to a week before the last time."""
        self.ponto_last_identifier = False
        # Whole days: a part of one does not say how many equal payments it has
        date_since = date_since.replace(hour=0, minute=0, second=0, microsecond=0)
        return super()._ponto_pull(date_since, date_until)

    def _ponto_get_transaction_vals(self, transaction):
        """The time is local already. The OCA would convert it once more, and a payment
        late in the evening would be of the next day."""
        vals = super()._ponto_get_transaction_vals(transaction)
        self._pan_check_currency(transaction["attributes"].get("currency"))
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
        self._pan_check_currency(self.pan_currency)
        originals = {}
        lines, values = super(
            OnlineBankStatementProvider, self.with_context(pan_originals=originals)
        )._gocardless_obtain_statement_data(date_since, date_until)
        for line in lines:
            line["pan_amount"] = originals.get(line["unique_import_id"])
        return lines, values

    def _gocardless_get_unique_import_id(self, tr):
        """The OCA begins with the reference, that some banks take from the contract: it
        is of more than one transaction."""
        for name in GOCARDLESS_IDS:
            if tr.get(name):
                return tr[name]
        return False

    def _gocardless_request_transactions(self, date_since, date_until):
        data = super()._gocardless_request_transactions(date_since, date_until)
        if "transactions" not in data:
            raise UserError(self.env._("The bank gave no answer."))
        booked = data["transactions"].get("booked", [])
        for transaction in booked:
            # Some banks use an id again. A day or two apart it is one that was moved.
            if transaction.get("transactionId") and transaction.get(
                "internalTransactionId"
            ):
                seen = self._pan_known(transaction["transactionId"])
                if seen and abs(seen.date - self._pan_day(transaction)) > LATE:
                    transaction.pop("transactionId")
        for name in GOCARDLESS_IDS:
            ids = Counter(map(self._gocardless_get_unique_import_id, booked))
            for transaction in booked:
                if ids[self._gocardless_get_unique_import_id(transaction)] > 1:
                    transaction.pop(name, None)
        originals = self.env.context.get("pan_originals", {})
        for transaction in booked:
            amount = float(
                (transaction.get("transactionAmount") or {}).get("amount", 0)
            )
            if not transaction.get("transactionId") and not transaction.get(
                "internalTransactionId"
            ):
                self._pan_check_reference(transaction, amount)
            originals[self._gocardless_get_unique_import_id(transaction)] = amount
            if not self.journal_id.currency_id:
                self._pan_to_company_currency(transaction)
        return data

    def _pan_day(self, transaction):
        return fields.Date.to_date(
            transaction.get("bookingDate") or transaction.get("valueDate")
        )

    def _pan_known(self, reference):
        """What has this id already, as the bank sent it or else in the books"""
        domain = [
            ("journal_id", "=", self.journal_id.id),
            ("unique_import_id", "=", self._pan_full_id(reference)),
        ]
        seen = self._pan_seen().search(domain, limit=1)
        Line = self.env["account.bank.statement.line"].sudo()
        return seen or Line.search(domain, limit=1)

    def _pan_check_reference(self, transaction, amount):
        """Only a reference, or nothing at all. When another day or amount has it already,
        it is not of this transaction; what it says decides then."""
        reference = transaction.get("entryReference")
        if reference:
            seen = self._pan_known(reference)
            if not seen or (
                seen.date == self._pan_day(transaction)
                and round(seen.amount - amount, 2) == 0
            ):
                return
        transaction.pop("entryReference", None)
        transaction["internalTransactionId"] = f"none-{uuid4()}"

    def _pan_to_company_currency(self, transaction):
        """The OCA does this only when the journal has a currency of its own."""
        amount = transaction.get("transactionAmount") or {}
        ours = self.journal_id.company_id.currency_id
        code = amount.get("currency")
        if not code or code == ours.name:
            return
        theirs = self.env["res.currency"].search([("name", "=", code)])
        if not theirs:
            raise UserError(self.env._("The currency %s is not active.", code))
        day = transaction.get("bookingDate") or transaction.get("valueDate")
        amount["amount"] = theirs._convert(
            float(amount["amount"]),
            ours,
            self.journal_id.company_id,
            fields.Date.to_date(day) or fields.Date.today(),
        )
        amount["currency"] = ours.name

    def _gocardless_get_token(self):
        token = super()._gocardless_get_token()
        if not token and self.gocardless_refresh_token:
            self.sudo().write(
                {
                    "gocardless_refresh_token": False,
                    "gocardless_refresh_expiration": False,
                }
            )
            token = super()._gocardless_get_token()
        return token

    # An error of the service is not a consent without accounts.

    def _pan_answer(self, data):
        if not data:
            raise UserError(self.env._("The bank gave no answer."))
        return data

    def _gocardless_request_requisition(self):
        return self._pan_answer(super()._gocardless_request_requisition())

    def _gocardless_request_account(self, account_id):
        return self._pan_answer(super()._gocardless_request_account(account_id))

    def _gocardless_request_agreement(self, agreement_id):
        return self._pan_answer(super()._gocardless_request_agreement(agreement_id))

    def action_check_gocardless_agreement(self):
        if self.gocardless_account_id and self.gocardless_requisition_expiration:
            self.sudo().write(
                {
                    "pan_requisition_id": self.pan_requisition_id
                    or self.gocardless_requisition_id,
                    "pan_requisition_ref": self.pan_requisition_ref
                    or self.gocardless_requisition_ref,
                }
            )
        return super().action_check_gocardless_agreement()

    def _gocardless_finish_requisition(self, dry=False):
        """The OCA calls this from a public page, for whatever has the reference in the
        address: an empty one is of every connection that has none."""
        if any(
            provider.service != "gocardless" or not provider.gocardless_requisition_id
            for provider in self
        ):
            return False
        before = self.sudo().read(
            [
                "gocardless_requisition_expiration",
                "pan_requisition_id",
                "pan_requisition_ref",
            ]
        )[0]
        until = before["gocardless_requisition_expiration"]
        try:
            with self.env.cr.savepoint():
                done = super()._gocardless_finish_requisition(dry=dry)
        except NO_ANSWER as error:
            _logger.warning("No answer about the consent of %s", self.name)
            self.sudo().message_post(
                body=self.env._("The bank gave no answer.")
                if not isinstance(error, UserError)
                else str(error)
            )
            return False
        if not done and not dry and until and until > fields.Datetime.now():
            # Not given: the consent that was there still counts.
            self.sudo().write(
                {
                    "gocardless_requisition_expiration": until,
                    "gocardless_requisition_id": before["pan_requisition_id"],
                    "gocardless_requisition_ref": before["pan_requisition_ref"],
                }
            )
        if done:
            self.sudo().write(
                {"pan_requisition_id": False, "pan_requisition_ref": False}
            )
            _response, details = self._gocardless_request(
                f"accounts/{self.gocardless_account_id}/details"
            )
            self.sudo().pan_currency = details.get("account", {}).get("currency")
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
