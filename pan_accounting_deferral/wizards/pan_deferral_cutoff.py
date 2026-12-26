# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

import json
from collections import defaultdict

from dateutil.relativedelta import relativedelta

from odoo import Command, api, fields, models
from odoo.exceptions import UserError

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
        last day of the month, in one entry. The next day it comes back."""
        self.ensure_one()
        self.env["account.move"].check_access("create")
        company = self.company_id
        day = month_end(self.date)
        Move = self.env["account.move"].with_company(company)
        journal = company._pan_deferral_setting("pan_deferral_journal_id")
        if not journal:
            Move._pan_ask_for_setting()
        if done := Move.search(
            [
                ("pan_deferral_cutoff", "=", True),
                ("company_id", "=", company.id),
                ("date", "=", day),
                ("state", "=", "posted"),
            ],
            limit=1,
        ):
            raise UserError(
                self.env._(
                    "%(entry)s is of this month already. Reset it to draft first.",
                    entry=done.display_name,
                )
            )
        if company._get_violated_lock_dates(day, False, journal):
            raise UserError(self.env._("This month is locked."))
        rows = self.env["pan.deferral.line"].search(
            [
                ("company_id", "=", company.id),
                ("date", ">", day),
                ("origin_move_id.date", "<=", day),
                ("origin_move_id.state", "=", "posted"),
                ("move_id", "=", False),
            ]
        )
        amounts = defaultdict(float)
        for row in rows:
            analytic = json.dumps(
                row.origin_line_id.analytic_distribution or {}, sort_keys=True
            )
            balance = row.amount if row.kind == "expense" else -row.amount
            amounts[row.account_id, row.deferred_account_id, analytic] += balance
        lines = []
        for (account, deferred, analytic), amount in amounts.items():
            balance = company.currency_id.round(amount)
            if not balance:
                continue
            shared = {
                "name": self.env._("Deferral"),
                "currency_id": company.currency_id.id,
                "tax_ids": [Command.clear()],
            }
            lines += [
                Command.create(
                    {
                        **shared,
                        "account_id": account.id,
                        "balance": -balance,
                        "analytic_distribution": json.loads(analytic) or False,
                    }
                ),
                Command.create(
                    {
                        **shared,
                        "account_id": deferred.id,
                        "balance": balance,
                        "analytic_distribution": False,
                    }
                ),
            ]
        if not lines:
            raise UserError(self.env._("Nothing to defer at the end of this month."))
        entry = Move.create(
            {
                "move_type": "entry",
                "journal_id": journal.id,
                "company_id": company.id,
                "date": day,
                "ref": self.env._("Deferrals at %s", fields.Date.to_string(day)),
                "pan_deferral_cutoff": True,
                "line_ids": lines,
            }
        )
        entry._post(soft=False)
        back = entry._reverse_moves(
            [
                {
                    "date": day + relativedelta(days=1),
                    "ref": self.env._("Reversal of: %s", entry.name),
                    "pan_deferral_origin_id": entry.id,
                }
            ]
        )
        back._post(soft=True)
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Deferred Entries"),
            "res_model": "account.move",
            "view_mode": "list,form",
            "domain": [("id", "in", (entry + back).ids)],
        }
