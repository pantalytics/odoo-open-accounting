# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

import json
from collections import defaultdict

from dateutil.relativedelta import relativedelta

from odoo import Command, api, fields, models
from odoo.exceptions import UserError

from odoo.addons.pan_accounting.locking import wait_for

from ..schedule import month_end


class PanDeferralCutoff(models.TransientModel):
    _name = "pan.deferral.cutoff"
    _description = "Generate Deferral Entries"

    company_id = fields.Many2one(
        "res.company", required=True, default=lambda self: self.env.company
    )
    date = fields.Date(
        string="Month Ending On",
        required=True,
        default=lambda self: (
            fields.Date.context_today(self) - relativedelta(day=1, days=1)
        ),
    )

    @api.onchange("date")
    def _onchange_date(self):
        if self.date:
            self.date = month_end(self.date)

    def generate(self):
        """What was invoiced and is about later months leaves the profit and loss on the
        last day of the month, in one entry for each company. The next day it comes back.
        Again for the same month: only what changed since."""
        self.ensure_one()
        self.env["account.move"].check_access("create")
        day = month_end(self.date)
        companies = self._pan_companies(day)
        wait_for(companies)
        entries, done = self.env["account.move"], self.env["account.move"]
        for company in companies:
            entry, earlier = self._pan_cutoff(company, day)
            entries |= entry
            done |= earlier
        if not entries:
            if done:
                raise UserError(
                    self.env._(
                        "%(entry)s is of this month already.",
                        entry=done[0].display_name,
                    )
                )
            raise UserError(self.env._("Nothing to defer at the end of this month."))
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Deferred Entries"),
            "res_model": "account.move",
            "view_mode": "list,form",
            "views": [
                (self.env.ref("account.view_move_tree").id, "list"),
                (False, "form"),
            ],
            "domain": [("id", "in", (entries + entries.pan_deferral_entry_ids).ids)],
        }

    def _pan_companies(self, day):
        """The company and its branches. One that is not selected on the screen, and has
        something to defer, is not passed over in silence."""
        companies = self.env.user.company_ids.filtered(
            lambda company: self.company_id in company.parent_ids
        )
        for company in companies - self.env.companies:
            if company == self.company_id or self._pan_rows(company, day):
                raise UserError(
                    self.env._(
                        "Select %s in the company menu too.", company.display_name
                    )
                )
        return companies & self.env.companies

    def _pan_rows(self, company, day):
        return (
            self.env["pan.deferral.line"]
            .sudo()
            .search(
                [
                    ("company_id", "=", company.id),
                    ("date", ">", day),
                    ("origin_move_id.date", "<=", day),
                    ("origin_move_id.state", "=", "posted"),
                    ("move_id", "=", False),
                ]
            )
        )

    def _pan_cutoff(self, company, day):
        """(the new entry, those of this month that were there)"""
        Move = self.env["account.move"].with_company(company)
        done = Move.search(
            [
                ("pan_deferral_cutoff", "=", True),
                ("company_id", "=", company.id),
                ("date", "=", day),
                ("state", "=", "posted"),
            ]
        ).filtered(
            lambda move: (
                not any(
                    other.state == "posted" and not other._pan_is_reversed()
                    for other in move.reversal_move_ids - move.pan_deferral_entry_ids
                )
            )
        )
        amounts = defaultdict(float)

        def add(account, analytic, balance):
            key = json.dumps(analytic or {}, sort_keys=True)
            amounts[account, key] += balance

        for row in self._pan_rows(company, day):
            balance = row.amount if row.kind == "expense" else -row.amount
            add(row.account_id, row.origin_line_id.analytic_distribution, -balance)
            add(row.deferred_account_id, False, balance)
        for item in done.line_ids:
            add(item.account_id, item.analytic_distribution, -item.balance)
        lines = [
            Command.create(
                {
                    "name": self.env._("Deferral"),
                    "currency_id": company.currency_id.id,
                    "tax_ids": [Command.clear()],
                    "account_id": account.id,
                    "balance": balance,
                    "analytic_distribution": json.loads(analytic) or False,
                }
            )
            for (account, analytic), amount in amounts.items()
            if (balance := company.currency_id.round(amount))
        ]
        if not lines:
            done._pan_to_do().unlink()
            return Move, done
        journal = company._pan_deferral_setting("pan_deferral_journal_id")
        if not journal:
            Move._pan_ask_for_setting()
        if company._get_violated_lock_dates(day, False, journal):
            raise UserError(self.env._("This month is locked."))
        entry = Move.create(
            {
                "move_type": "entry",
                "journal_id": journal.id,
                "company_id": company.id,
                "date": day,
                "ref": self.env._("Deferrals at %s", fields.Date.to_string(day)),
                "line_ids": lines,
            }
        )
        entry.sudo().pan_deferral_cutoff = True
        entry._post(soft=False)
        done._pan_to_do().unlink()
        return entry, done
