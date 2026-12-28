# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from collections import defaultdict

from dateutil.relativedelta import relativedelta

from odoo import Command, api, fields, models
from odoo.exceptions import RedirectWarning, UserError

from ..schedule import month_end, spread


class AccountMove(models.Model):
    _inherit = "account.move"

    pan_deferral_origin_id = fields.Many2one(
        "account.move",
        string="Deferral Of",
        readonly=True,
        copy=False,
        index="btree_not_null",
        ondelete="set null",
        check_company=True,
    )
    pan_deferral_entry_ids = fields.One2many(
        "account.move", "pan_deferral_origin_id", string="Deferred Entries", copy=False
    )
    pan_deferral_entry_count = fields.Integer(
        compute="_compute_pan_deferral_entry_count"
    )
    pan_deferral_cutoff = fields.Boolean(readonly=True, copy=False)
    pan_has_dates = fields.Boolean(compute="_compute_pan_has_dates")

    @api.depends(
        "invoice_line_ids.start_date",
        "invoice_line_ids.end_date",
        "invoice_line_ids.must_have_dates",
    )
    def _compute_pan_has_dates(self):
        """Dates that are saved, or that a product asks for. Not the ones that somebody
        types: another column at that moment takes the cursor away."""
        for move in self:
            move.pan_has_dates = any(
                line.start_date or line.end_date
                for line in move._origin.invoice_line_ids
            ) or any(line.must_have_dates for line in move.invoice_line_ids)

    @api.depends("pan_deferral_entry_ids.state")
    def _compute_pan_deferral_entry_count(self):
        for move in self:
            move.pan_deferral_entry_count = len(
                move.pan_deferral_entry_ids.filtered(lambda e: e.state != "cancel")
            )

    def _pan_flow_fields(self):
        return super()._pan_flow_fields() | {
            "pan_deferral_origin_id",
            "pan_deferral_entry_ids",
            "pan_deferral_cutoff",
        }

    def action_pan_deferral_entries(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Deferred Entries"),
            "res_model": "account.move",
            "view_mode": "list,form",
            "views": [
                (self.env.ref("account.view_move_tree").id, "list"),
                (False, "form"),
            ],
            "domain": [
                ("pan_deferral_origin_id", "=", self.id),
                ("state", "!=", "cancel"),
            ],
            "context": {"create": False},
        }

    def action_pan_deferral_origin(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "res_model": "account.move",
            "view_mode": "form",
            "res_id": self.pan_deferral_origin_id.id,
        }

    def _pan_cutoff_reversed(self):
        """The cutoff that this entry of a user reverses, or of which it reverses the
        reversal. What brings a cutoff back the next day is of the app itself."""
        self.ensure_one()
        move = self
        while origin := move.reversed_entry_id:
            if move.pan_deferral_origin_id == origin:
                break
            if origin.pan_deferral_cutoff:
                return origin
            move = origin
        return self.browse()

    def _pan_follow_cutoff(self):
        """A cutoff that is reversed does not come back the next day either."""
        for cutoff in self.sudo().filtered(lambda move: move.state == "posted"):
            others = cutoff.reversal_move_ids - cutoff.pan_deferral_entry_ids
            if others.filtered(
                lambda move: move.state == "posted" and not move._pan_is_reversed()
            ):
                cutoff.pan_deferral_entry_ids._pan_take_back(cutoff.company_id)
            else:
                cutoff._pan_bring_back()

    def _post(self, soft=True):
        for move in self.filtered("reversed_entry_id"):
            if not (cutoff := move._pan_cutoff_reversed()):
                continue
            both = defaultdict(float)
            for item in (move | move.reversed_entry_id).line_ids:
                both[item.account_id] += item.balance
            if any(not move.company_currency_id.is_zero(b) for b in both.values()):
                raise UserError(
                    self.env._(
                        "Reverse all of %s, or set it back to draft.",
                        move.reversed_entry_id.display_name,
                    )
                )
            # As if it was never there: on its own day, whatever day was proposed
            if move.state == "draft" and move.date != cutoff.date:
                move.date = cutoff.date
        posted = super()._post(soft)
        for move in posted.filtered("reversed_entry_id"):
            move._pan_cutoff_reversed()._pan_follow_cutoff()
        for move in posted:
            if move.is_invoice(include_receipts=True):
                move._pan_defer()
                move._pan_warn_cutoffs()
            elif move.pan_deferral_cutoff:
                move._pan_follow_cutoff()
        return posted

    def _pan_bring_back(self):
        """What a cutoff takes out of the profit and loss comes back the next day."""
        self.ensure_one()
        if self.pan_deferral_entry_ids.filtered(
            lambda entry: (
                entry.state != "cancel"
                and (entry.state != "posted" or not entry._pan_is_reversed())
            )
        ):
            return
        self.sudo()._reverse_moves(
            [
                {
                    "date": self.date + relativedelta(days=1),
                    "ref": self.env._("Reversal of: %s", self.name),
                    "pan_deferral_origin_id": self.id,
                }
            ]
        )._post(soft=True)

    def _pan_warn_cutoffs(self):
        """An invoice of a month that has its cutoff already came late, or is taken back:
        a to-do on that cutoff, once."""
        for move in self.sudo():
            rows = move.env["pan.deferral.line"].search(
                [("origin_move_id", "=", move.id), ("move_id", "=", False)]
            )
            if not rows:
                continue
            cutoffs = self.sudo().search(
                [
                    ("pan_deferral_cutoff", "=", True),
                    ("company_id", "=", move.company_id.id),
                    ("state", "=", "posted"),
                    ("date", ">=", move.date),
                    ("date", "<", max(rows.mapped("date"))),
                ]
            )
            for cutoff in cutoffs.filtered(lambda entry: not entry._pan_to_do()):
                user = cutoff.create_uid
                if not user.active or user.share:
                    user = self.env.user
                cutoff.with_context(mail_activity_quick_update=True).activity_schedule(
                    "mail.mail_activity_data_todo",
                    summary=self.env._(
                        "Generate the deferral entries of this month again"
                    ),
                    user_id=user.id,
                )

    def _pan_to_do(self):
        return self.activity_ids.filtered("automated")

    def button_draft(self):
        cutoffs = self.browse()
        for move in self.filtered("reversed_entry_id"):
            cutoffs |= move._pan_cutoff_reversed()
        result = super().button_draft()
        self._pan_undo_deferral()
        cutoffs._pan_follow_cutoff()
        return result

    def button_cancel(self):
        result = super().button_cancel()
        self._pan_undo_deferral()
        return result

    def _pan_undo_deferral(self):
        """The invoice, or the entry of a cutoff, is taken back: so is what came of it."""
        moves = self.sudo()
        moves._pan_warn_cutoffs()
        moves.env["pan.deferral.line"].search(
            [("origin_move_id", "in", moves.ids)]
        ).unlink()
        for move in moves:
            move.pan_deferral_entry_ids._pan_take_back(move.company_id)

    def _pan_deferred_costs(self):
        """{invoice line: balance}: its amount, with the tax on it that cannot be deducted,
        and without the private part. In the currency of the company, as it was booked:
        what is paid in advance does not follow the exchange rate."""
        lines = self.invoice_line_ids.filtered(
            lambda line: (
                line.display_type == "product"
                and line.start_date
                and line.end_date
                and line.account_id.internal_group in ("income", "expense")
            )
        )
        if not lines:
            return {}
        amounts = {line: line.balance for line in lines}
        base_lines, _tax_lines = self._get_rounded_base_and_tax_lines()
        self.env["account.tax"]._add_accounting_data_in_base_lines_tax_details(
            base_lines, self.company_id
        )
        for base_line in base_lines:
            line = base_line["record"]
            if line not in amounts or base_line["special_type"]:
                continue
            for tax_data in base_line["tax_details"]["taxes_data"]:
                for rep in tax_data["tax_reps_data"]:
                    if not rep["tax_rep"]._get_aml_target_tax_account():
                        amounts[line] += self.direction_sign * rep["tax_amount"]
        return {
            line: self.company_currency_id.round(amount * line.deductible_amount / 100)
            for line, amount in amounts.items()
        }

    def _pan_defer(self):
        """The whole amount leaves the profit and loss on the day of the invoice, and
        comes back at the end of each month it is about."""
        self.ensure_one()
        amounts = self._pan_deferred_costs()
        if not amounts:
            return
        company, currency = self.company_id, self.company_currency_id
        method = company._pan_deferral_setting("pan_deferral_method")
        rows = []
        for line, amount in amounts.items():
            schedule = spread(
                amount,
                method,
                line.start_date,
                line.end_date,
                self.date,
                currency.round,
            )
            if [day for day, _amount in schedule] == [month_end(self.date)]:
                continue  # all of it is of the month it is booked in
            kind = (
                "revenue" if line.account_id.internal_group == "income" else "expense"
            )
            account = company._pan_deferral_setting(f"pan_deferred_{kind}_account_id")
            if not account:
                self._pan_ask_for_setting(kind)
            rows += [
                {
                    "origin_line_id": line.id,
                    "kind": kind,
                    "deferred_account_id": account.id,
                    "date": day,
                    "amount": amount if kind == "expense" else -amount,
                }
                for day, amount in schedule
                if not currency.is_zero(amount)
            ]
        rows = self.env["pan.deferral.line"].sudo().create(rows)
        if company._pan_deferral_setting("pan_deferral_generate") == "post":
            self._pan_make_deferral_entries(rows)

    def _pan_ask_for_setting(self, kind=None):
        what = {
            "revenue": self.env._("the account for deferred revenue"),
            "expense": self.env._("the account for deferred expenses"),
            None: self.env._("the journal for deferrals"),
        }[kind]
        text = self.env._("Choose %s in the settings first.", what)
        if self:
            text = self.env._(
                "%(invoice)s has a line with a start and an end date. %(text)s",
                invoice=self.display_name,
                text=text,
            )
        if not self.env.user.has_group("base.group_system"):
            raise UserError(self.env._("%s Ask your administrator.", text))
        raise RedirectWarning(
            text,
            self.env.ref("account.action_account_config").id,
            self.env._("Go to Settings"),
        )

    def _pan_make_deferral_entries(self, rows):
        if not rows:
            return
        journal = self.company_id._pan_deferral_setting("pan_deferral_journal_id")
        if not journal:
            self._pan_ask_for_setting()
        per_day = defaultdict(rows.browse)
        for row in rows:
            per_day[row.date] |= row
        first, *others = (
            self.env["account.move"]
            .sudo()
            .with_company(self.company_id)
            .create(
                [
                    self._pan_deferral_entry_vals(journal, self.date, rows, -1),
                    *(
                        self._pan_deferral_entry_vals(journal, day, day_rows, 1)
                        for day, day_rows in per_day.items()
                    ),
                ]
            )
        )
        for entry, day_rows in zip(others, per_day.values(), strict=True):
            day_rows.move_id = entry
        (first + self.env["account.move"].union(*others))._post(soft=True)

    def _pan_deferral_entry_vals(self, journal, day, rows, sign):
        """One entry for all lines of the invoice. sign -1: out of the profit and loss."""
        amounts = defaultdict(float)
        for row in rows:
            balance = row.amount if row.kind == "expense" else -row.amount
            amounts[row.origin_line_id, row.deferred_account_id] += sign * balance
        lines = []
        for (line, account), balance in amounts.items():
            shared = {
                "name": " - ".join(filter(None, (self.name, line.name))),
                "partner_id": line.partner_id.id,
                "currency_id": self.company_currency_id.id,
                "tax_ids": [Command.clear()],
            }
            lines += [
                Command.create(
                    {
                        **shared,
                        "account_id": line.account_id.id,
                        "balance": balance,
                        "analytic_distribution": line.analytic_distribution,
                    }
                ),
                Command.create(
                    {
                        **shared,
                        "account_id": account.id,
                        "balance": -balance,
                        "analytic_distribution": False,
                    }
                ),
            ]
        return {
            "move_type": "entry",
            "journal_id": journal.id,
            "company_id": self.company_id.id,
            "date": day,
            "ref": self.env._("Deferral of %s", self.name),
            "pan_deferral_origin_id": self.id,
            "line_ids": lines,
        }

    def _copy_recurring_entries(self):
        """The next invoice of a recurring one is about the next period."""
        copies = [("auto_post_origin_id", "in", self.auto_post_origin_id.ids)]
        before = self.search(copies)
        result = super()._copy_recurring_entries()
        copies = [("auto_post_origin_id", "in", self.auto_post_origin_id.ids)]
        for move in self.search(copies) - before - self:
            months = {"monthly": 1, "quarterly": 3, "yearly": 12}.get(move.auto_post)
            for line in move.invoice_line_ids.filtered("start_date"):
                start, end = line.start_date, line.end_date
                following = fields.Date.add(end, months=months)
                line.write(
                    {
                        "start_date": fields.Date.add(start, months=months),
                        "end_date": (
                            month_end(following) if end == month_end(end) else following
                        ),
                    }
                )
        return result
