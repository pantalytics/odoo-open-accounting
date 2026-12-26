# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

import json
import logging
from collections import defaultdict

from dateutil.relativedelta import relativedelta

from odoo import Command, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools import SQL, format_date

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
    _inherit = ["mail.thread"]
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
        check_company=True,
    )
    line_ids = fields.One2many("pan.transfer.line", "transfer_id", copy=True)
    move_ids = fields.One2many("account.move", "pan_transfer_id", string="Entries")
    move_count = fields.Integer(compute="_compute_move_count")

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

    @api.depends("move_ids")
    def _compute_move_count(self):
        for transfer in self:
            transfer.move_count = len(transfer.move_ids)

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

    def write(self, vals):
        fixed = {"account_ids", "line_ids", "company_id", "date_start", "frequency"}
        if fixed & set(vals) and any(t.state != "draft" for t in self):
            raise UserError(
                self.env._("Set the transfer back to draft to change what it moves.")
            )
        result = super().write(vals)
        if vals.get("date_stop"):
            for transfer in self:
                if late := transfer._pan_own_moves().filtered(
                    lambda move, transfer=transfer: (
                        move.state == "posted" and move.date > transfer.date_stop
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
        for transfer in self:
            if transfer.state != "draft":
                raise UserError(
                    self.env._("%s is running already.", transfer.display_name)
                )
            if not transfer.account_ids or not transfer.line_ids:
                raise UserError(
                    self.env._("Fill in the accounts, and where they go to.")
                )
            transfer.state = "running"
        self._pan_run()

    def action_run(self):
        self._pan_run()

    def action_draft(self):
        moves = self.sudo().move_ids.filtered(
            lambda move: move.state != "cancel" and not move.reversal_move_ids
        )
        moves._unlink_or_reverse()
        self.state = "draft"

    def action_view_moves(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Transfer Entries"),
            "res_model": "account.move",
            "view_mode": "list,form",
            "domain": [("pan_transfer_id", "=", self.id)],
            "context": {"create": False},
        }

    # --- Entries ---------------------------------------------------------------------

    @api.model
    def _pan_cron(self):
        for transfer in self.search([("state", "=", "running")]):
            try:
                with self.env.cr.savepoint():
                    transfer._pan_run()
            except Exception:
                _logger.exception("Automatic transfer %s failed", transfer.id)
                self.env.invalidate_all()

    def _pan_own_moves(self):
        """The entries of the transfer, and those that take one of them back"""
        moves = self.sudo().move_ids
        return moves | moves.reversal_move_ids

    def _pan_period_ends(self):
        """Of every period that is over"""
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
            if end > last or (ends and end <= ends[-1]):
                return ends
            ends.append(end)
            number += 1

    def _pan_items(self, last, own):
        """[(date, account id, analytic, partner id, balance)] of the posted items, of the
        entries of this transfer or of all others"""
        accounts = self.account_ids
        if own:
            accounts |= self.line_ids.account_id
        moves = self._pan_own_moves().ids
        items = self.env["account.move.line"].sudo()
        items.flush_model()
        self.env["account.move"].flush_model()
        self.env.cr.execute(
            SQL(
                """SELECT date, account_id, analytic_distribution, partner_id,
                          SUM(balance)
                     FROM account_move_line
                    WHERE company_id = %s AND parent_state = 'posted'
                      AND account_id IN %s AND date BETWEEN %s AND %s
                      AND %s
                 GROUP BY date, account_id, analytic_distribution, partner_id""",
                self.company_id.id,
                tuple(accounts.ids),
                self.date_start,
                last,
                SQL("move_id IN %s", tuple(moves or [0]))
                if own
                else SQL("move_id NOT IN %s", tuple(moves or [0])),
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
            transfer.lock_for_update(allow_referencing=True)
            if ends := transfer._pan_period_ends():
                transfer._pan_make_entries(ends)

    def _pan_make_entries(self, ends):
        lock = self.company_id._get_user_fiscal_lock_date(self.journal_id)
        booked = self._pan_items(ends[-1], own=False)
        moved = self._pan_items(ends[-1], own=True)
        currency, made, vals = self.company_id.currency_id, defaultdict(float), []
        for end in ends:
            if end <= lock:
                continue
            target, done = defaultdict(float), defaultdict(float, made)
            for day, account, analytic, partner, balance in booked:
                if day <= end:
                    for goes_to, share in self.line_ids._pan_shares(analytic, partner):
                        target[goes_to, analytic] += float(balance) * share
                        target[account, analytic] -= float(balance) * share
            for day, account, analytic, _partner, balance in moved:
                if day <= end:
                    done[account, analytic] += float(balance)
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
                made[key] += amount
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
    partner_ids = fields.Many2many("res.partner", string="Only Partners")
    analytic_account_ids = fields.Many2many(
        "account.analytic.account",
        string="Only Analytic Accounts",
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
        """[(account id, share)] for an item. The first line with a filter that fits takes
        it; what fits none is for the lines without."""
        analytic = {int(i) for key in json.loads(analytic) for i in key.split(",")}
        for line in self.filtered("has_filter"):
            if line.partner_ids and partner not in line.partner_ids.ids:
                continue
            if line.analytic_account_ids and not (
                analytic & set(line.analytic_account_ids.ids)
            ):
                continue
            return [(line.account_id.id, line.percent / 100)]
        return [
            (line.account_id.id, line.percent / 100)
            for line in self
            if not line.has_filter
        ]
