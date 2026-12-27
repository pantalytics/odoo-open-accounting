# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

import json
import logging
from collections import defaultdict

from dateutil.relativedelta import relativedelta

from odoo import Command, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import SQL, format_date

from odoo.addons.pan_accounting.locking import (
    CONFLICT,
    take_free,
    try_again,
    wait_for,
)

_logger = logging.getLogger(__name__)

MONTHS = {"month": 1, "quarter": 3, "year": 12}
NOT_THESE = (
    "asset_receivable",
    "liability_payable",
    "asset_cash",
    "liability_credit_card",
)
DOMAIN = f"[('account_type', 'not in', {NOT_THESE}), ('currency_id', '=', False)]"


class PanTransfer(models.Model):
    _name = "pan.transfer"
    _description = "Automatic Transfer"
    _inherit = ["pan.flow.fields", "mail.thread"]
    _order = "sequence, id"
    _check_company_auto = True

    name = fields.Char(required=True, tracking=True)
    active = fields.Boolean(default=True)
    sequence = fields.Integer(default=10)
    state = fields.Selection(
        [("draft", "Draft"), ("running", "Running")],
        default="draft",
        required=True,
        readonly=True,
        copy=False,
        tracking=True,
    )
    company_id = fields.Many2one(
        "res.company", required=True, default=lambda self: self.env.company, index=True
    )
    journal_id = fields.Many2one(
        "account.journal",
        domain="[('type', '=', 'general')]",
        compute="_compute_journal_id",
        store=True,
        readonly=False,
        precompute=True,
        required=True,
        check_company=True,
    )
    frequency = fields.Selection(
        [("month", "Monthly"), ("quarter", "Quarterly"), ("year", "Yearly")],
        default="month",
        required=True,
    )
    date_start = fields.Date(
        string="From",
        required=True,
        default=lambda self: fields.Date.start_of(
            fields.Date.context_today(self), "month"
        ),
    )
    date_stop = fields.Date(string="To", tracking=True)
    account_ids = fields.Many2many(
        "account.account",
        string="From Accounts",
        domain=DOMAIN,
        ondelete="restrict",
        context={"active_test": False},
        check_company=True,
    )
    line_ids = fields.One2many("pan.transfer.line", "transfer_id", copy=True)
    move_ids = fields.One2many("account.move", "pan_transfer_id", string="Entries")
    move_count = fields.Integer(compute="_compute_move_count")
    date_next = fields.Date(string="Next Transfer", compute="_compute_date_next")

    _dates = models.Constraint(
        "CHECK(date_stop IS NULL OR date_stop >= date_start)",
        "The last day is before the first day.",
    )

    @api.depends("company_id")
    def _compute_journal_id(self):
        Journal = self.env["account.journal"]
        for transfer in self:
            if transfer.journal_id.company_id not in transfer.company_id.parent_ids:
                transfer.journal_id = Journal.search(
                    [
                        *Journal._check_company_domain(transfer.company_id),
                        ("type", "=", "general"),
                    ],
                    limit=1,
                )

    @api.depends("move_ids.state")
    def _compute_move_count(self):
        for transfer in self:
            transfer.move_count = len(
                transfer.move_ids.filtered(lambda move: move.state != "cancel")
            )

    @api.depends("state", "date_start", "date_stop", "frequency")
    @api.depends_context("tz")
    def _compute_date_next(self):
        """The end of the period that is not over yet"""
        for transfer in self:
            running = transfer.state == "running" and transfer.date_start
            transfer.date_next = running and transfer._pan_periods()[1]

    @api.constrains("account_ids", "line_ids")
    def _check_lines(self):
        for transfer in self:
            accounts = transfer.account_ids | transfer.line_ids.account_id
            if wrong := accounts.filtered(
                lambda account: account.account_type in NOT_THESE or account.currency_id
            ):
                raise ValidationError(
                    self.env._(
                        "%s cannot be used in a transfer.", wrong[0].display_name
                    )
                )
            if both := transfer.account_ids & transfer.line_ids.account_id:
                raise ValidationError(
                    self.env._(
                        "%s is on both sides of the transfer.", both[0].display_name
                    )
                )
            shares = transfer.line_ids.filtered(lambda line: not line.has_filter)
            if sum(shares.mapped("percent")) > 100.000001:
                raise ValidationError(
                    self.env._("Together the lines are more than 100%.")
                )

    def _pan_flow_fields(self):
        return super()._pan_flow_fields() | {"move_ids"}

    def write(self, vals):
        fixed = {"account_ids", "line_ids", "company_id", "date_start", "frequency"}
        if fixed & set(vals) and any(t.state != "draft" for t in self):
            raise UserError(
                self.env._("Set the transfer back to draft to change what it moves.")
            )
        result = super().write(vals)
        if "date_stop" in vals or vals.get("active"):
            self._pan_check_others()
        if vals.get("date_stop"):
            for transfer in self.filtered(lambda t: t.state == "running"):
                if late := transfer.sudo().move_ids.filtered(
                    lambda move, transfer=transfer: (
                        move.state == "posted"
                        and move.date > transfer.date_stop
                        and not move._pan_is_reversed()
                    )
                ):
                    raise UserError(
                        self.env._(
                            "There is an entry of %s already.",
                            format_date(self.env, late[0].date),
                        )
                    )
        return result

    @api.ondelete(at_uninstall=False)
    def _unlink_except_running(self):
        for transfer in self:
            if transfer.state != "draft":
                raise UserError(
                    self.env._(
                        "Set %s back to draft before you delete it.",
                        transfer.display_name,
                    )
                )

    def copy_data(self, default=None):
        return [
            vals
            if "name" in (default or {})
            else {**vals, "name": self.env._("%s (copy)", transfer.name)}
            for transfer, vals in zip(self, super().copy_data(default), strict=True)
        ]

    def action_start(self):
        self.check_access("write")
        for transfer in self:
            if transfer.state != "draft":
                raise UserError(
                    self.env._("%s is running already.", transfer.display_name)
                )
            if not transfer.account_ids or not transfer.line_ids:
                raise UserError(
                    self.env._("Fill in the accounts, and where they go to.")
                )
            transfer._check_lines()
            transfer.sudo().state = "running"
        self._pan_check_others()
        return self._pan_run_and_tell()

    def _pan_run_and_tell(self):
        """How many entries it made: none is an answer too"""
        before = self.sudo().move_ids
        self._pan_run()
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "type": "success",
                "message": self.env._(
                    "New entries: %s", len(self.sudo().move_ids - before)
                ),
                "next": {"type": "ir.actions.client", "tag": "soft_reload"},
            },
        }

    def _pan_check_others(self):
        """Two transfers from one account would each count what the other took, and a
        circle of them would never end."""
        for transfer in self.filtered(lambda t: t.state == "running" and t.active):
            others = self.search(
                [
                    ("state", "=", "running"),
                    ("company_id", "=", transfer.company_id.id),
                    ("id", "!=", transfer.id),
                    "|",
                    ("date_stop", "=", False),
                    ("date_stop", ">=", transfer.date_start),
                ]
            )
            if transfer.date_stop:
                others = others.filtered(
                    lambda other, transfer=transfer: (
                        other.date_start <= transfer.date_stop
                    )
                )
            for other in others:
                if both := other.account_ids & transfer.account_ids:
                    raise UserError(
                        self.env._(
                            "%(transfer)s moves %(account)s already. Use one transfer "
                            "for each account.",
                            transfer=other.display_name,
                            account=both[0].display_name,
                        )
                    )
            reached, following = set(), transfer.line_ids.account_id
            while following:
                reached |= set(following.ids)
                following = others.filtered(
                    lambda other, following=following: other.account_ids & following
                ).line_ids.account_id.filtered(
                    lambda account, reached=reached: account.id not in reached
                )
            if back := transfer.account_ids.filtered(
                lambda account, reached=reached: account.id in reached
            ):
                raise UserError(
                    self.env._(
                        "With the transfers that are running, what leaves %s comes back "
                        "to it.",
                        back[0].display_name,
                    )
                )

    def action_run(self):
        self.check_access("write")
        return self._pan_run_and_tell()

    def action_draft(self):
        self.check_access("write")
        for transfer in self.sudo():
            transfer.move_ids._pan_take_back(transfer.company_id)
        self.sudo().state = "draft"

    def action_view_moves(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Transfer Entries"),
            "res_model": "account.move",
            "view_mode": "list,form",
            "views": [
                (self.env.ref("account.view_move_tree").id, "list"),
                (False, "form"),
            ],
            "domain": [("pan_transfer_id", "=", self.id), ("state", "!=", "cancel")],
            "context": {"create": False},
        }

    # --- Entries ---------------------------------------------------------------------

    @api.model
    def _pan_cron(self):
        transfers = self.search([("state", "=", "running")])
        for number, transfer in enumerate(transfers, start=1):
            try:
                with self.env.cr.savepoint():
                    if free := take_free(transfer):
                        free._pan_run()
                    else:
                        try_again(self.env)
            except CONFLICT:  # somebody books in the same journal
                self.env.invalidate_all()
                try_again(self.env)
            except Exception:
                _logger.exception("Automatic transfer %s failed", transfer.id)
                self.env.invalidate_all()
            # The next one starts with what others booked in the meantime.
            left = len(transfers) - number
            if not self.env["ir.cron"]._commit_progress(1, remaining=left) and left:
                break

    def _pan_own_moves(self):
        """The entries of the transfer, and those that take one of them back"""
        moves = self.sudo().move_ids
        return moves | moves._pan_reversals()

    def _pan_periods(self):
        """The last days of the periods that are over, and the one that comes next"""
        self.ensure_one()
        last = fields.Date.subtract(fields.Date.context_today(self), days=1)
        if self.date_stop:
            last = min(last, self.date_stop)
        ends, number = [], 1
        while True:
            months = relativedelta(months=number * MONTHS[self.frequency], days=-1)
            end = self.date_start + months
            if self.date_stop and end > self.date_stop:
                end = self.date_stop
            if ends and end <= ends[-1]:
                return ends, False
            if end > last:
                return ends, end
            ends.append(end)
            number += 1

    def _pan_items(self, last, own):
        """[(date, account id, analytic, partner id, balance)] of the posted items, by
        date: of the entries of this transfer, or of all others on its accounts"""
        moves = self._pan_own_moves()
        if own:
            # With another start date than before: an entry of before it, and what took
            # it back, say nothing about the days that count now.
            moves = moves.filtered(
                lambda move: (
                    move.date >= self.date_start
                    and (move.reversed_entry_id.date or move.date) >= self.date_start
                )
            )
        ids = tuple(moves.ids or [0])
        items = self.env["account.move.line"].sudo()
        items.flush_model()
        self.env["account.move"].flush_model()
        self.env.cr.execute(
            SQL(
                """SELECT date, account_id, analytic_distribution, partner_id,
                          SUM(balance)
                     FROM account_move_line
                    WHERE company_id = %s AND parent_state = 'posted'
                      AND date BETWEEN %s AND %s AND %s
                 GROUP BY date, account_id, analytic_distribution, partner_id
                 ORDER BY date""",
                self.company_id.id,
                self.date_start,
                last,
                SQL("move_id IN %s", ids)
                if own
                else SQL(
                    # Nor what an earlier transfer took back of before this one: it
                    # belongs to the days that were not its own
                    """account_id IN %s AND move_id NOT IN %s AND move_id NOT IN (
                       SELECT back.id FROM account_move back
                         JOIN account_move move ON move.id = back.reversed_entry_id
                        WHERE move.pan_transfer_id IS NOT NULL AND move.date < %s)""",
                    tuple(self.account_ids.ids or [0]),
                    ids,
                    self.date_start,
                ),
            )
        )
        return [
            (day, account, json.dumps(analytic or {}, sort_keys=True), partner, amount)
            for day, account, analytic, partner, amount in self.env.cr.fetchall()
        ]

    def _pan_run(self):
        """At the end of every period: what was booked up to that day, less what went over
        up to that day. So an entry that comes late still goes over, in its own period, or
        when that is locked in the first one that is open."""
        for transfer in self.filtered(lambda transfer: transfer.state == "running"):
            wait_for(transfer)
            if ends := transfer._pan_periods()[0]:
                transfer._pan_make_entries(ends)

    def _pan_make_entries(self, ends):
        lock = self.company_id._get_user_fiscal_lock_date(self.journal_id)
        booked = iter(self._pan_items(ends[-1], own=False))
        moved = iter(self._pan_items(ends[-1], own=True))
        next_booked, next_moved = next(booked, None), next(moved, None)
        currency, vals, shares = self.company_id.currency_id, [], {}
        target, done = defaultdict(float), defaultdict(float)
        for end in ends:
            while next_booked and next_booked[0] <= end:
                _day, account, analytic, partner, balance = next_booked
                if (analytic, partner) not in shares:
                    shares[analytic, partner] = self.line_ids._pan_shares(
                        analytic, partner
                    )
                for goes_to, part, share in shares[analytic, partner]:
                    target[goes_to, part] += float(balance) * share
                    target[account, part] -= float(balance) * share
                next_booked = next(booked, None)
            while next_moved and next_moved[0] <= end:
                _day, account, analytic, _partner, balance = next_moved
                done[account, analytic] += float(balance)
                next_moved = next(moved, None)
            if end <= lock:
                continue
            items = {
                key: currency.round(currency.round(target[key]) - done[key])
                for key in sorted({*target, *done})
            }
            # The cent of the rounding stays on an account that is moved from.
            if cent := currency.round(sum(items.values())):
                sources = [key for key in items if key[0] in self.account_ids.ids]
                items[max(sources, key=lambda key: abs(items[key]))] -= cent
            items = {
                key: currency.round(amount)
                for key, amount in items.items()
                if not currency.is_zero(amount)
            }
            if items:
                vals.append(self._pan_entry_vals(end, items))
            for key, amount in items.items():
                done[key] += amount
        moves = (
            self.env["account.move"].sudo().with_company(self.company_id).create(vals)
        )
        moves._post(soft=False)

    def _pan_entry_vals(self, end, items):
        return {
            "move_type": "entry",
            "journal_id": self.journal_id.id,
            "company_id": self.company_id.id,
            "date": end,
            "ref": self.name,
            "pan_transfer_id": self.id,
            "line_ids": [
                Command.create(
                    {
                        "account_id": account,
                        "name": self.name,
                        "balance": amount,
                        "currency_id": self.company_id.currency_id.id,
                        "analytic_distribution": json.loads(analytic) or False,
                        "tax_ids": [Command.clear()],
                    }
                )
                for (account, analytic), amount in items.items()
            ],
        }


class PanTransferLine(models.Model):
    _name = "pan.transfer.line"
    _description = "Automatic Transfer Line"
    _order = "sequence, id"
    _check_company_auto = True

    transfer_id = fields.Many2one(
        "pan.transfer", required=True, index=True, ondelete="cascade"
    )
    sequence = fields.Integer(default=10)
    company_id = fields.Many2one(related="transfer_id.company_id", store=True)
    account_id = fields.Many2one(
        "account.account",
        string="To Account",
        domain=DOMAIN,
        required=True,
        check_company=True,
    )
    percent = fields.Float(string="Percentage", default=100, digits=(16, 6))
    # A filter that loses its last record would let everything through.
    partner_ids = fields.Many2many(
        "res.partner",
        string="Only Partners",
        domain="['|', ('parent_id', '=', False), ('is_company', '=', True)]",
        ondelete="restrict",
        context={"active_test": False},
    )
    analytic_account_ids = fields.Many2many(
        "account.analytic.account",
        string="Only Analytic Accounts",
        ondelete="restrict",
        context={"active_test": False},
        check_company=True,
    )
    has_filter = fields.Boolean(compute="_compute_has_filter")

    _percent = models.Constraint(
        "CHECK(percent > 0 AND percent <= 100)",
        "Take a percentage above 0, up to 100.",
    )

    @api.depends("partner_ids", "analytic_account_ids")
    def _compute_has_filter(self):
        for line in self:
            line.has_filter = bool(line.partner_ids or line.analytic_account_ids)

    @api.model_create_multi
    def create(self, vals_list):
        lines = super().create(vals_list)
        lines._pan_check_draft()
        return lines

    def write(self, vals):
        self._pan_check_draft()
        return super().write(vals)

    def unlink(self):
        self._pan_check_draft()
        return super().unlink()

    def _pan_check_draft(self):
        if any(transfer.state != "draft" for transfer in self.transfer_id):
            raise UserError(
                self.env._("Set the transfer back to draft to change what it moves.")
            )

    def _pan_shares(self, analytic, partner):
        """[(account id, analytic, share)] for an item. The first line with a filter that
        fits takes it; what fits none is for the lines without. Of an item that is spread
        over analytic accounts, each part goes its own way."""
        parts = [(analytic, set(), 1.0)]
        if self.analytic_account_ids:
            parts = self._pan_analytic_parts(json.loads(analytic))
        result = []
        for part, accounts, share in parts:
            lines = self.filtered("has_filter").filtered(
                lambda line, accounts=accounts: (
                    (not line.partner_ids or partner in line.partner_ids.ids)
                    and (
                        not line.analytic_account_ids
                        or accounts & set(line.analytic_account_ids.ids)
                    )
                )
            )[:1] or self.filtered(lambda line: not line.has_filter)
            result += [
                (line.account_id.id, part, share * line.percent / 100) for line in lines
            ]
        return result

    def _pan_analytic_parts(self, distribution):
        """[(analytic, account ids, share)], together 1. Rows that have a plan in common
        divide the item. Rows of other plans go over each other: each plan is spread over
        all of it. More than 100% on a plan, or less than 0%, keeps
        the item in one part."""
        Account = self.env["account.analytic.account"].sudo()
        rows, totals = [], defaultdict(float)
        for key, percent in distribution.items():
            ids = [int(i) for i in key.split(",")]
            plans = {
                account.root_plan_id.id for account in Account.browse(ids).exists()
            }
            rows.append((ids, plans, percent / 100))
            for plan in plans:
                totals[plan] += percent / 100
        if any(total > 1 + 1e-9 for total in totals.values()) or any(
            share < 0 for _ids, _plans, share in rows
        ):
            # More than all of it, or less than nothing, cannot be divided
            accounts = {account for ids, _plans, _share in rows for account in ids}
            return [(json.dumps(distribution, sort_keys=True), accounts, 1.0)]
        parts = [((), frozenset(), 1.0)]

        def place(ids, plans, share):
            """Over the parts that have nothing of these plans yet. Returns what is left"""
            nonlocal parts
            room = sum(part for _ids, taken, part in parts if not taken & plans)
            if room < 1e-9:
                return share
            ratio, placed = min(share / room, 1), []
            for before, taken, part in parts:
                if taken & plans:
                    placed.append((before, taken, part))
                    continue
                placed.append(((*before, *ids), taken | plans, part * ratio))
                placed.append((before, taken, part * (1 - ratio)))
            parts = [part for part in placed if part[2] > 1e-9]
            return share - room * ratio

        # What names more plans first: the others fill what those plans have left
        for ids, plans, share in sorted(rows, key=lambda row: -len(row[1])):
            left = place(ids, plans, share)
            if left > 1e-9 and len(plans) > 1:
                for account in Account.browse(ids).exists():
                    place(account.ids, {account.root_plan_id.id}, left)
        return [
            (
                json.dumps({",".join(map(str, ids)): 100.0} if ids else {}),
                set(ids),
                share,
            )
            for ids, _plans, share in parts
        ]
