# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

import logging
from collections import defaultdict
from copy import deepcopy

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools import SQL, float_compare, float_round, split_every

from ..locking import CONFLICT, take_free, try_again
from .bank_text import (
    LOWER,
    MIN_NUMBER,
    SEPARATORS,
    UPPER,
    ends_with,
    has_check_number,
    has_letters,
    numbers,
    plain,
    tells_apart,
    words,
)

_logger = logging.getLogger(__name__)

# More transactions than this in one import are matched by a scheduled action
MATCH_AT_ONCE = 200
MATCH_PER_BATCH = 50
CREATE_PER_BATCH = 250


class AccountBankStatementLine(models.Model):
    _inherit = "account.bank.statement.line"

    pan_contact_guessed = fields.Boolean(
        string="Contact Found by Name",
        help="The contact was found by a name that looks like it, not by the bank "
        "account. Nothing is booked on it without a check.",
        copy=False,
    )
    pan_to_match = fields.Boolean(string="Waiting to Be Matched", copy=False)

    @api.model_create_multi
    def create(self, vals_list):
        """Odoo gets slower for each line the more it makes in one go"""
        if len(vals_list) <= CREATE_PER_BATCH:
            return super().create(vals_list)
        self = self.with_context(pan_match_later=True)
        lines = self.browse()
        for vals in split_every(CREATE_PER_BATCH, vals_list, list):
            self._pan_count_small_tables()
            lines += super().create(vals)
            self.env.flush_all()
        return lines

    def _pan_count_small_tables(self):
        """In new books PostgreSQL still thinks that there are no entries. Then Odoo's
        search for the payments of the new ones takes minutes instead of milliseconds."""
        self.env.cr.execute(
            "SELECT reltuples FROM pg_class WHERE oid = 'account_move_line'::regclass"
        )
        if self.env.cr.fetchone()[0] < 1000:
            self.env.cr.execute("ANALYZE account_move, account_move_line")

    def write(self, vals):
        if "partner_id" in vals and "pan_contact_guessed" not in vals:
            vals = {**vals, "pan_contact_guessed": False}
        return super().write(vals)

    def _recompute_suspense_line(self, data, *args, **kwargs):
        """Two repairs of what OCA does when the user picks and drops items.

        Dropping an invoice in a foreign currency left its exchange difference behind.
        And a customer who pays more than the invoice: the rest goes to the customer's
        account, but Reconcile was switched off. That is for a rest without an account."""
        picked = {i for line in data for i in line.get("counterpart_line_ids") or ()}
        data = [
            line
            for line in data
            if not line.get("is_exchange_counterpart")
            or line.get("original_exchange_line_id") in picked
        ]
        res = super()._recompute_suspense_line(data, *args, **kwargs)
        suspense = self.journal_id.suspense_account_id.id
        if not res["can_reconcile"] and res["data"]:
            res["can_reconcile"] = all(
                line["account_id"][0] and line["account_id"][0] != suspense
                for line in res["data"]
            )
        return self._pan_mark_on_account(res)

    # Which contact -------------------------------------------------------------

    def _pan_is_for_later(self):
        """A bank file of a year would keep the user waiting until the server stops it"""
        context = self.env.context
        return not context.get("pan_matching") and (
            context.get("pan_match_later") or len(self) > MATCH_AT_ONCE
        )

    def _retrieve_partner(self):
        """OCA takes any contact whose name contains the one the bank gives. That is good
        enough for a suggestion. Known is a contact by its bank account, or one that was
        on the line already."""
        if self._pan_is_for_later():
            return
        open_lines = self.filtered(lambda line: not line.is_reconciled)
        given = open_lines.filtered("partner_id")
        super()._retrieve_partner()
        found = open_lines.filtered("partner_id")
        numbers_of = {
            line: "".join(
                char for char in line.account_number if char.isalnum()
            ).upper()
            for line in found
            if line.account_number
        }
        owners = defaultdict(set)
        for account in (
            self.env["res.partner.bank"]
            .sudo()
            .search(
                [
                    ("sanitized_acc_number", "in", list(set(numbers_of.values()))),
                    ("company_id", "in", [False, *found.company_id.ids]),
                    ("partner_id.active", "=", True),
                ]
            )
        ):
            for company in account.company_id or found.company_id:
                owners[account.sanitized_acc_number, company].add(
                    account.partner_id.commercial_partner_id
                )
        guessed = found.filtered(
            lambda line: (
                (people := owners[numbers_of.get(line), line.company_id])
                != {line.partner_id.commercial_partner_id}
                and (people or line not in given)
            )
        )
        guessed.write({"pan_contact_guessed": True})

    # Which invoice -------------------------------------------------------------

    def _pan_items_query(self, texts, tails, amounts):
        """The open items with one of these numbers as a reference, and those of one of
        these amounts whose number ends in one of these digits. It goes once through what
        is open: with so many bank lines each line cannot do that by itself."""

        def is_plain(label):
            return SQL(
                "regexp_replace(translate(%s, %s, %s), %s, '', 'g')",
                label,
                UPPER,
                LOWER,
                SEPARATORS,
            )

        def is_in(value, options, kind):
            return SQL(
                "%s IN (SELECT unnest(%s::%s[]))", value, list(options), SQL(kind)
            )

        reference = SQL.identifier("t", "plain")
        return SQL(
            """
            SELECT ml.id, ml.company_id, ml.currency_id, ml.amount_residual_currency,
                   m.commercial_partner_id, m.payment_reference, ml.ref, m.name,
                   m.move_type IN ('out_invoice', 'out_refund', 'out_receipt')
              FROM account_move_line ml
              JOIN account_account a ON a.id = ml.account_id AND a.reconcile
              JOIN account_move m ON m.id = ml.move_id
             WHERE ml.parent_state = 'posted'
               AND NOT ml.reconciled
               AND ml.company_id IN %(companies)s
               AND EXISTS (
                       SELECT 1
                         FROM (VALUES (%(payment_reference)s), (%(ref)s), (%(name)s))
                              AS t(plain)
                        WHERE %(is_named)s OR (%(is_tail)s AND %(is_amount)s)
                   )
          ORDER BY ml.id
            """,
            companies=tuple(self.company_id.ids),
            payment_reference=is_plain(SQL.identifier("m", "payment_reference")),
            ref=is_plain(SQL.identifier("ml", "ref")),
            name=is_plain(SQL.identifier("m", "name")),
            is_named=is_in(reference, texts, "text"),
            is_tail=is_in(SQL("right(%s, %s)", reference, MIN_NUMBER), tails, "text"),
            is_amount=is_in(
                SQL("ml.amount_residual_currency::float8"), amounts, "float8"
            ),
        )

    def _pan_matches(self):
        """The open items that the bank's text names, and what is certain enough to book.

        Returns {line id: (item ids, certain)}. Two candidates are a choice, and that is
        for a person. Booked without knowing the contact is only
        - our own invoice number, with its letters, for exactly what is open
        - a reference with a check number that is right and is on one open item, for
          exactly what is open
        and with a contact that is known, for an item of that contact
        - its number or reference, or the last digits of it, for exactly what is open
        - a part of what is open, only on our own invoice number with its letters, or
          our own payment reference with a check number: a vendor's number is also a
          customer number, a postcode, a time or a group of an IBAN
        - all invoices named in the text, when they add up to the payment"""
        self.flush_recordset()
        self.env["account.move"].flush_model()
        self.env["account.move.line"].flush_model()
        named = {line: numbers(line.payment_ref) for line in self}
        ends = {
            line: {
                word
                for word in words(line.payment_ref)
                if len(word) >= MIN_NUMBER and word.isdecimal()
            }
            for line in self
        }
        amounts = {line: line._pan_amount() for line in self}
        texts = set().union(*named.values())
        if not texts:
            return {}
        self.env.cr.execute(
            self._pan_items_query(
                texts,
                {word[-MIN_NUMBER:] for some in ends.values() for word in some},
                set(amounts.values()),
            )
        )
        # Many items can have a year or a word as their reference. Those are looked up
        # with the amount.
        clear, vague, tails = defaultdict(list), defaultdict(list), defaultdict(list)
        used = defaultdict(set)
        for (
            id_,
            company,
            currency,
            amount,
            contact,
            *labels,
            is_ours,
        ) in self.env.cr.fetchall():
            reference, _ref, own = labels if is_ours else (None, None, None)
            cents = round(amount, 2)
            for label in {label for label in labels if label}:
                key = plain(label)
                part_of = (label == own and has_letters(label)) or (
                    label == reference and has_check_number(label)
                )
                item = (
                    id_,
                    currency,
                    float(amount),
                    contact,
                    label,
                    label == own,
                    part_of,
                )
                used[company, key].add(id_)
                if tells_apart(label):
                    clear[company, key].append(item)
                else:
                    vague[company, key, currency, float(cents)].append(item)
                end = company, currency, float(cents), key[-MIN_NUMBER:]
                tails[end].append(item)
        found = {}
        for line in self:
            amount, company = amounts[line], line.company_id
            money = (
                line.foreign_currency_id
                or line.journal_id.currency_id
                or company.currency_id
            )
            contact = line.partner_id.commercial_partner_id.id
            known = bool(contact) and not line.pan_contact_guessed
            certain, sums = {}, {}
            cents = round(amount, 2)
            for key in named[line]:
                for id_, currency, rest, owner, label, own, part_of in clear.get(
                    (company.id, key), []
                ) + vague.get((company.id, key, money.id, cents), []):
                    if contact and owner != contact:
                        continue
                    is_clear = tells_apart(label)
                    if is_clear:
                        sums[id_] = rest if currency == money.id else None
                    if rest * amount <= 0:
                        continue
                    same = currency == money.id
                    exact = same and money.compare_amounts(rest, amount) == 0
                    part = same and money.compare_amounts(abs(rest), abs(amount)) > 0
                    # A part, or more than is open: a date is not enough for that
                    if not exact and not (is_clear and (known or has_letters(label))):
                        continue
                    certain[id_] = certain.get(id_, False) or bool(
                        (exact and known)
                        or (exact and own and has_letters(label))
                        or (
                            exact
                            and has_check_number(label)
                            and len(used[company.id, key]) == 1
                        )
                        or (part and known and part_of)
                    )
            if not certain:
                for word in ends[line]:
                    end = company.id, money.id, cents, word[-MIN_NUMBER:]
                    for id_, _currency, _rest, owner, label, *_own in tails.get(
                        end, []
                    ):
                        if ends_with(label, word) and contact in (False, owner):
                            certain[id_] = known
            if (
                known
                and len(sums) > 1
                and None not in sums.values()
                and money.compare_amounts(sum(sums.values()), amount) == 0
            ):
                found[line.id] = (list(sums), True)
            elif len(certain) == 1:
                found[line.id] = (list(certain), all(certain.values()))
        return found

    def _do_auto_reconcile_invoices_query(self):
        """OCA takes any open invoice of which the number, the payment reference or the
        label *contains* the bank's text. A bank that sends no text sends "/", and that is
        in every invoice number: with one open invoice any receipt paid it. And "Invoice
        INV/2026/00012, thanks" was matched with nothing. See _pan_matches for ours."""
        query = super()._do_auto_reconcile_invoices_query()
        for text in ("ILIKE", "is NULL OR"):
            oca = [clause for clause in query._where_clauses if text in clause.code]
            if len(oca) != 1:
                raise NotImplementedError(
                    "account_reconcile_oca matches in another way"
                )
            query._where_clauses.remove(oca[0])
        pairs = [
            (line, items[0])
            for line, items in self.env.context.get("pan_pairs", ())
            if len(items) == 1
        ] or [(0, 0)]
        query.add_where(
            SQL(
                "%s IN %s",
                SQL.identifier("account_move_line", "id"),
                tuple(item for _line, item in pairs),
            )
        )
        query.add_join(
            "JOIN",
            "pan_match",
            SQL(
                "(SELECT * FROM (VALUES %s) AS v(line_id, item_id))",
                SQL(", ").join(SQL("(%s, %s)", *pair) for pair in pairs),
            ),
            SQL(
                "pan_match.line_id = %s AND pan_match.item_id = %s",
                SQL.identifier(self._table, "id"),
                SQL.identifier("account_move_line", "id"),
            ),
        )
        return query

    def _do_auto_reconcile_invoices(self):
        if not self:
            return self, self
        only_certain = self.env.context.get("pan_auto_reconcile")
        pairs = tuple(
            (line, tuple(items))
            for line, (items, certain) in self._pan_matches().items()
            if certain or not only_certain
        )
        _rest, done = super(
            AccountBankStatementLine, self.with_context(pan_pairs=pairs)
        )._do_auto_reconcile_invoices()
        done = self.browse(done.ids)
        for line_id, items in pairs:
            if len(items) == 1:
                continue
            line = self.browse(line_id)
            line.reconcile_data_info = line._default_reconcile_data()
            found = self.env["account.move.line"].browse(items)
            # First what goes the other way, or an invoice gets less than its credit
            # note makes room for
            for item in found.sorted(lambda item: item.balance * line.amount > 0):
                line._add_account_move_line(item)
            if line.reconcile_data_info.get("can_reconcile"):
                done |= line
        return self - done, done

    # On the screen -------------------------------------------------------------

    def _do_auto_reconcile(self, reconcile_if_possible=True):
        """What nothing is found for is marked. As long as nobody touches such a line, the
        screen looks at what is open now, and not on the day of the import."""
        super()._do_auto_reconcile(reconcile_if_possible)
        on_screen = not (
            reconcile_if_possible or self.env.context.get("pan_auto_reconcile")
        )
        for line in self.filtered(lambda line: not line.is_reconciled):
            info = line.reconcile_data_info or {}
            if {row["kind"] for row in info.get("data", [])} == {
                "liquidity",
                "suspense",
            }:
                line._pan_propose(on_screen)

    @api.depends("reconcile_data", "is_reconciled")
    def _compute_reconcile_data_info(self):
        result = super()._compute_reconcile_data_info()
        on_screen = not self.env.context.get("pan_auto_reconcile")
        for line in self.filtered(
            lambda line: line.reconcile_data and not line.is_reconciled
        ):
            info = line.reconcile_data_info
            if info.get("pan_untouched"):
                line._pan_propose(on_screen)
                line.can_reconcile = line.reconcile_data_info["can_reconcile"]
            else:
                line.reconcile_data_info = line._pan_mark_on_account(info)
        return result

    def _pan_propose(self, on_screen):
        """The one open item of this contact for exactly this amount. The bank's text does
        not name it, so that is for a person to say: it is never booked in the
        background."""
        self.ensure_one()
        self.reconcile_data_info = self._default_reconcile_data()
        if on_screen:
            money = self._get_reconcile_currency()
            amount = self._pan_amount()
            same = self._pan_open_items().filtered(
                lambda item: (
                    item.currency_id == money
                    and money.compare_amounts(item.amount_residual_currency, amount)
                    == 0
                )
            )
            if len(same) == 1:
                self._add_account_move_line(same)
        self.reconcile_data_info = {**self.reconcile_data_info, "pan_untouched": True}

    def _add_account_move_line(self, move_line, keep_current=False):
        """What is only proposed makes way for what somebody picks, and picking the same is
        a yes. On the screen a click on it takes it off, as OCA has it."""
        info = self.reconcile_data_info
        if info.get("pan_untouched"):
            if move_line.id not in info["counterparts"]:
                self.reconcile_data_info = self._default_reconcile_data()
            elif not self.env.context.get("pan_click"):
                self.reconcile_data_info = {**info, "pan_untouched": False}
                self.can_reconcile = info["can_reconcile"]
                return None
        return super()._add_account_move_line(move_line, keep_current=keep_current)

    @api.onchange("add_account_move_line_id")
    def _onchange_add_account_move_line_id(self):
        clicked = self.with_context(pan_click=True)
        return super(
            AccountBankStatementLine, clicked
        )._onchange_add_account_move_line_id()

    @api.onchange("manual_model_id")
    def _onchange_manual_model_id(self):
        """A model on a line that nobody touched is for all of it"""
        if self.manual_model_id and self.reconcile_data_info.get("pan_untouched"):
            self.reconcile_data_info = self._default_reconcile_data()
        return super()._onchange_manual_model_id()

    @api.onchange("manual_reference", "manual_delete")
    def _onchange_manual_reconcile_reference(self):
        """A click on a row only shows it. Taking a row off is a choice."""
        before = deepcopy(self.reconcile_data_info)
        only_looks = before.get("pan_untouched") and not self.manual_delete
        result = super()._onchange_manual_reconcile_reference()
        if only_looks:
            self._pan_still_untouched(before)
        return result

    @api.onchange(
        "manual_account_id",
        "manual_partner_id",
        "manual_name",
        "manual_amount",
        "analytic_distribution",
        "manual_amount_in_currency",
    )
    def _onchange_manual_reconcile_vals(self):
        """Another contact on a line for which nobody chose anything: what is proposed is
        of that contact, not of the old one."""
        before = deepcopy(self.reconcile_data_info)
        contact = self.partner_id
        result = super()._onchange_manual_reconcile_vals()
        if not before.get("pan_untouched"):
            return result
        if self.partner_id != contact:
            self._pan_propose(True)
            name = self.partner_id.display_name
            data = [
                {**row, "partner_id": [self.partner_id.id, name]}
                if row["kind"] == "liquidity"
                else row
                for row in self.reconcile_data_info["data"]
            ]
            self.reconcile_data_info = {**self.reconcile_data_info, "data": data}
            self.can_reconcile = self.reconcile_data_info["can_reconcile"]
        elif self._pan_choices(before) == self._pan_choices(self.reconcile_data_info):
            self._pan_still_untouched(before)
        return result

    @api.model
    def _pan_choices(self, info):
        """What a person can fill in on the rows"""
        return [
            (
                row["reference"],
                row["account_id"][0],
                (row.get("partner_id") or [False])[0],
                row["name"],
                float_round(row["amount"], precision_digits=6),
                row.get("analytic_distribution") or {},
            )
            for row in info["data"]
        ]

    def _pan_still_untouched(self, info):
        self.reconcile_data_info = {**info, "manual_reference": self.manual_reference}
        self.can_reconcile = info["can_reconcile"]

    def _pan_amount(self):
        return self.amount_currency if self.foreign_currency_id else self.amount

    def _pan_open_items(self, contact=None):
        """What this money can be for: what is open of the contact, on the same side"""
        self.ensure_one()
        Item = self.env["account.move.line"]
        line = self._origin or self
        contact = (contact or self.partner_id).commercial_partner_id
        if not contact or not self.amount:
            return Item
        waiting = self.env["account.journal"].search(
            [("suspense_account_id", "!=", False)]
        )
        return Item.search(
            [
                ("partner_id.commercial_partner_id", "=", contact._origin.id),
                ("company_id", "=", line.company_id.id),
                ("parent_state", "=", "posted"),
                ("reconciled", "=", False),
                ("account_id.reconcile", "=", True),
                ("account_id", "not in", waiting.suspense_account_id.ids),
                ("move_id", "!=", line.move_id.id),
                ("amount_residual", ">" if self.amount > 0 else "<", 0),
            ]
        )

    @api.model
    def _pan_mark_on_account(self, info):
        """Money on the account of a contact without an invoice looked as if it was
        matched"""
        accounts = self.env["account.account"].browse(
            {row["account_id"][0] for row in info["data"] if row["account_id"][0]}
        )
        owed = accounts.filtered(
            lambda account: (
                account.account_type in ("asset_receivable", "liability_payable")
            )
        ).ids
        data = [
            {
                **row,
                "pan_on_account": row["account_id"][0] in owed
                and row["kind"] != "liquidity"
                and not row.get("counterpart_line_ids")
                and not row.get("move_id"),
            }
            for row in info["data"]
        ]
        return {**info, "data": data}

    def _pan_left_open(self):
        """The open items of the contact, when Reconcile would book all of the money on
        its account. With an invoice, a write-off or a model it is a choice."""
        contact = self._pan_on_account_of()
        if not contact:
            return self.env["account.move.line"]
        return self._pan_open_items(contact)

    def _pan_on_account_of(self):
        """The contact on the row that is booked, that can be another one than on the
        bank line"""
        self.ensure_one()
        rows = [
            row
            for row in self.reconcile_data_info.get("data", [])
            if row["kind"] != "liquidity"
        ]
        if (
            self.is_reconciled
            or len(rows) != 1
            or not rows[0].get("pan_on_account")
            or rows[0].get("reconcile_model_id")
        ):
            return self.env["res.partner"]
        contact = (rows[0].get("partner_id") or [False])[0]
        return self.env["res.partner"].browse(contact or [])

    def action_to_check(self):
        """This books the line as well. Not on account by itself: it is to be checked."""
        self.ensure_one()
        if self._pan_left_open():
            self.move_id.checked = False
            return None
        return super().action_to_check()

    def _auto_reconcile(self):
        """What is not certain enough to book is ready for the user to validate"""
        if self._pan_is_for_later():
            self.write({"pan_to_match": True})
            self.env.ref("pan_accounting.ir_cron_match_bank_lines").sudo()._trigger()
            return None
        result = super(
            AccountBankStatementLine, self.with_context(pan_auto_reconcile=True)
        )._auto_reconcile()
        waiting = self.filtered(
            lambda line: (
                not line.is_reconciled
                and not (line.reconcile_data or {}).get("counterparts")
            )
        )
        waiting._do_auto_reconcile_invoices()
        return result

    @api.model
    def _pan_cron_match(self):
        """The bank lines of a big import, a few at a time. A line that somebody works on
        already is left alone, and one that fails waits for the user. One that somebody
        saves at this moment comes a few minutes later."""
        later = self.browse()

        def waiting():
            return [("pan_to_match", "=", True), ("id", "not in", later.ids)]

        while found := self.search(waiting(), limit=MATCH_PER_BATCH, order="id"):
            lines = take_free(found)
            later |= found - lines
            lines.write({"pan_to_match": False})
            for some in lines.grouped("company_id").values():
                try:
                    with self.env.cr.savepoint():
                        some._pan_match_now()
                except Exception:
                    _logger.warning("Matching bank lines one by one", exc_info=True)
                    self.env.invalidate_all()
                    for line in some:
                        try:
                            with self.env.cr.savepoint():
                                line._pan_match_now()
                        except CONFLICT:  # an invoice of it is changed right now
                            self.env.invalidate_all()
                            later |= line
                            line.pan_to_match = True
                        except Exception:
                            _logger.exception("Bank line %s is not matched", line.id)
                            self.env.invalidate_all()
            if later:
                try_again(self.env)
            if not self.env["ir.cron"]._commit_progress(
                len(lines), remaining=self.search_count(waiting())
            ):
                break

    def _pan_match_now(self):
        todo = self.with_company(self.company_id).with_context(pan_matching=True)
        todo = todo.filtered(
            lambda line: not (line.is_reconciled or line.reconcile_data)
        )
        todo._retrieve_partner()
        todo._auto_reconcile()

    def reconcile_bank_line(self):
        """At an import OCA looks up all matches first and books them after that. So when
        a customer paid an invoice twice, the second line was matched with an invoice that
        was paid by then, and the import of the whole file failed. That line now is
        matched again with what is open, or waits for the user.

        The screen hides Reconcile when there is nothing to book. A call from outside was
        told that it had worked, and the line stayed open. On a line that is reconciled
        already there is nothing left to do.

        The button asks first when this books on account while invoices are open."""
        self.ensure_one()
        if self.is_reconciled:
            return None
        if self.env.context.get("pan_ask_first") and self._pan_left_open():
            return {
                "type": "ir.actions.act_window",
                "name": self.env._("Book on Account"),
                "res_model": "pan.book.on.account",
                "view_mode": "form",
                "target": "new",
                "context": {"default_line_id": self.id},
            }
        if self.env.context.get("pan_auto_reconcile") and self._pan_is_outdated():
            self.clean_reconcile()
            info = self.reconcile_data_info
            if not (info.get("counterparts") and info.get("can_reconcile")):
                return None
        elif not (
            self.env.context.get("pan_auto_reconcile")
            or self.reconcile_data_info.get("can_reconcile")
        ):
            raise UserError(self.env._("Choose an invoice or an account first."))
        return super().reconcile_bank_line()

    def pan_book_on_account(self, account_id, label=None):
        """Book all of an open bank line on one account, as bank charges. The fields for
        this on the form are not stored, so they do nothing in a call from outside."""
        self.ensure_one()
        if self.is_reconciled:
            raise UserError(
                self.env._("This transaction is reconciled. Unreconcile it first.")
            )
        Account = self.env["account.account"].with_company(self.company_id)
        account = Account.search(
            [("id", "=", account_id), *Account._check_company_domain(self.company_id)]
        )
        if not account:
            raise UserError(
                self.env._("%s has no such account.", self.company_id.display_name)
            )
        known = self._default_reconcile_data()
        bank = [row for row in known["data"] if row["kind"] == "liquidity"]
        info = self._recompute_suspense_line(
            bank, known["reconcile_auxiliary_id"], False
        )
        for row in info["data"]:
            if row["kind"] == "suspense":
                row.update(
                    kind="other",
                    account_id=[account.id, account.display_name],
                    name=label or row["name"],
                )
        self.reconcile_data_info = self._recompute_suspense_line(
            info["data"], info["reconcile_auxiliary_id"], False
        )
        self.reconcile_bank_line()
        return True

    def _pan_is_outdated(self):
        """Is less open on an item than this line was going to pay?"""
        for vals in self.reconcile_data_info.get("data", []):
            items = self.env["account.move.line"].browse(
                vals.get("counterpart_line_ids") or []
            )
            if items and (
                any(items.mapped("reconciled"))
                or float_compare(
                    abs(vals["amount"]),
                    abs(sum(items.mapped("amount_residual"))),
                    precision_rounding=self.company_id.currency_id.rounding,
                )
                > 0
            ):
                return True
        return False

    def _reconcile_data_by_model(self, data, reconcile_model, reconcile_auxiliary_id):
        """The write-off of a rule is in the currency of the company. OCA converted it
        once more when the bank line has a foreign currency, so a part stayed over."""
        new_data, auxiliary_id = super()._reconcile_data_by_model(
            data, reconcile_model, reconcile_auxiliary_id
        )
        company_currency = self.company_id.currency_id
        currency = self._get_reconcile_currency()
        if currency == company_currency:
            return new_data, auxiliary_id
        known = [line for line in data if line["kind"] != "suspense"]
        total = sum(line["amount"] for line in known if line["kind"] == "liquidity")
        rate = (self.amount_currency or self.amount) / total if total else 0.0
        for line in new_data[len(known) :]:
            amount = line["balance"]
            line.update(
                amount=amount,
                debit=max(amount, 0.0),
                credit=max(-amount, 0.0),
                currency_amount=currency.round(amount * rate),
            )
        return new_data, auxiliary_id
