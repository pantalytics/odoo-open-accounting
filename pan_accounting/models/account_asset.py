# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

import calendar
from collections import defaultdict

from dateutil.relativedelta import relativedelta

from odoo import SUPERUSER_ID, models
from odoo.tools import html2plaintext

from odoo.addons.account_asset_management.models.account_asset import DummyFy

from ..locking import CONFLICT, take_free, try_again, wait_for


class AccountAsset(models.Model):
    _inherit = "account.asset"

    def _get_fy_info(self, date):
        """The fiscal year as the depreciation lines divide it. They are at the end of a
        month or a quarter, so with a fiscal year to 15 July the line of 31 July is in the
        next one, with all of July in it. OCA gave each year its days, and set the
        difference off on the last line of the year."""
        info = super()._get_fy_info(date)
        months = {"month": 1, "quarter": 3}.get(self.method_period)
        if not months:
            return info

        def last_line(day):
            """The last day up to this one that has a line"""
            ends = day + relativedelta(days=1)
            return ends - relativedelta(months=(ends.month - 1) % months, day=1, days=1)

        if date > last_line(info["date_to"]):
            info = super()._get_fy_info(info["date_to"] + relativedelta(days=1))
        start = last_line(info["date_from"] - relativedelta(days=1))
        start += relativedelta(days=1)
        stop = last_line(info["date_to"])
        return dict(
            info,
            date_from=start,
            date_to=stop,
            record=DummyFy(date_from=start, date_to=stop),
        )

    def _get_fy_duration_factor(self, entry, firstyear):
        """A year in months, and the first and the last month in days, as the amount per
        month is the same all year. OCA took days for the year: 1200 a year from 1 February
        on was 98.08 in February and 100 in the months after it."""
        if not self.prorata or self.days_calc or self.use_leap_years:
            return super()._get_fy_duration_factor(entry, firstyear)
        start = entry["fy"].date_from
        end = entry["date_stop"]
        if firstyear and self.date_start > start:
            start = self.date_start
        first = calendar.monthrange(start.year, start.month)[1]
        last = calendar.monthrange(end.year, end.month)[1]
        months = (end.year - start.year) * 12 + end.month - start.month
        return (months - 1 + (first - start.day + 1) / first + end.day / last) / 12

    def _compute_depreciation_table(self):
        """An asset until an end date, with a year amount from the days: a few short or
        long months, and the first or the last line was below zero. Then per day."""
        table = super()._compute_depreciation_table()
        currency = self.company_id.currency_id
        sign = -1 if self.depreciation_base < 0 else 1
        if self.method == "linear" and any(
            currency.compare_amounts(sign * line["amount"], 0) < 0
            for entry in table
            for line in entry["lines"]
        ):
            asset = self.with_context(pan_depreciate_per_day=True)
            table = super(AccountAsset, asset)._compute_depreciation_table()
        return table

    def _compute_depreciation_amount_per_fiscal_year(self, table, dates, start, stop):
        table = super()._compute_depreciation_amount_per_fiscal_year(
            table, dates, start, stop
        )
        if self.env.context.get("pan_depreciate_per_day"):
            for entry in table:
                entry["day_amount"] = self.depreciation_base / ((stop - start).days + 1)
        return table

    def _compute_entries(self, date_end, check_triggers=False):
        """Post Depreciation, by hand or at night, leaves a locked period alone and says so.
        Odoo would book the entry on the first open day, and nobody would know."""
        self = self.with_context(pan_skip_locked=True)
        # Before the savepoint that OCA has for each line: in there, that somebody else
        # posted one at the same moment would be an error in the log
        self.env["account.asset.line"].search(
            self._pan_waiting_domain(date_end)
        )._pan_to_post()
        moves, errors = super()._compute_entries(date_end, check_triggers)
        waiting = self.env["account.asset.line"].search(
            self._pan_waiting_domain(date_end)
        )
        locked = waiting.filtered(lambda line: line._pan_locked())
        for text in locked._pan_tell_locked():
            errors += "\n" + text
        return moves, errors

    def _pan_waiting_domain(self, date_end):
        return [
            ("asset_id", "in", self.ids),
            ("type", "=", "depreciate"),
            ("init_entry", "=", False),
            ("line_date", "<=", date_end),
            ("move_check", "=", False),
        ]


class AccountAssetLine(models.Model):
    _inherit = "account.asset.line"

    def _pan_locked(self):
        journal = self.asset_id.profile_id.journal_id
        return bool(
            self.company_id._get_violated_lock_dates(self.line_date, False, journal)
        )

    def _setup_move_data(self, depreciation_date):
        """The entry of an asset of a branch is of the branch. It is in the journal of the
        profile, which is mostly one of the parent, and got the company of that."""
        return {
            **super()._setup_move_data(depreciation_date),
            "company_id": self.asset_id.company_id.id,
        }

    def _pan_to_post(self):
        """Two at once, or a screen that is old: the second one waits here, starts again
        when the first one is done, and then finds the entry of it. The night run does not
        wait: it would start all over, tomorrow. It comes back for what somebody has."""
        if self.env.context.get("cron_id"):
            free = take_free(self)
            if free != self:
                try_again(self.env)
            self = free
        else:
            wait_for(self)
        return self.filtered(lambda line: not line.move_id)

    def create_move(self):
        self = self.exists()._pan_to_post()
        if self.env.context.get("pan_skip_locked"):
            self = self.filtered(lambda line: not line._pan_locked())
        if not self.env.context.get("cron_id"):
            return super().create_move()
        try:
            with self.env.cr.savepoint():
                return super().create_move()
        except CONFLICT:  # not the line, but its asset or the numbers of the journal
            self.env.invalidate_all()
            try_again(self.env)
            return []

    def unlink_move(self):
        """Take an entry back. A draft is deleted, OCA set it to draft first and failed.
        With the audit trail a posted entry stays, so it is reversed."""
        for line in self:
            move = line.move_id
            if move.state == "draft" and not move._is_protected_by_audit_trail():
                move.with_context(force_delete=True, unlink_from_asset=True).unlink()
                line.with_context(
                    unlink_from_asset=True
                ).update_asset_line_after_unlink_move()
            elif move.state == "posted" and move._is_protected_by_audit_trail():
                return {
                    "name": self.env._("Reverse Move"),
                    "type": "ir.actions.act_window",
                    "res_model": "wiz.asset.move.reverse",
                    "view_mode": "form",
                    "target": "new",
                    "context": {
                        **self.env.context,
                        "active_model": line._name,
                        "active_ids": line.ids,
                        "active_id": line.id,
                    },
                }
            else:
                return super(AccountAssetLine, line).unlink_move()
        return True

    def update_asset_line_after_unlink_move(self):
        """An asset that is not removed after all is in use, unless nothing is left of
        its value. The lines still to come went with the removal: make them again."""
        asset = self.asset_id
        removal = self.type == "remove"
        result = super().update_asset_line_after_unlink_move()
        if removal and asset.state == "close" and asset.value_residual:
            asset.state = "open"
            asset.compute_depreciation_board()
        return result

    def _pan_tell_locked(self):
        """One activity per depreciation journal, not one per night."""
        texts = []
        per_journal = defaultdict(self.browse)
        for line in self:
            per_journal[line.asset_id.profile_id.journal_id] |= line
        for journal, lines in per_journal.items():
            assets = lines.asset_id
            names = ", ".join(assets[:10].mapped("display_name"))
            text = self.env._(
                "%(count)s depreciation lines of %(first)s to %(last)s are in a locked "
                "period and were not posted: %(assets)s. Open the period, or post them "
                "from the asset: they are then booked on the first open day.",
                count=len(lines),
                first=min(lines.mapped("line_date")),
                last=max(lines.mapped("line_date")),
                assets=names + (", ..." if len(assets) > 10 else ""),
            )
            texts.append(text)
            journal.sudo()._pan_locked_activity(text, assets)
        return texts


class AccountAssetRemove(models.TransientModel):
    _inherit = "account.asset.remove"

    def remove(self):
        """OCA leaves the company of the entry to its journal, as with depreciation"""
        asset = self.env["account.asset"].browse(self.env.context.get("active_id"))
        self = self.with_context(default_company_id=asset.company_id.id)
        return super().remove()


class AccountJournal(models.Model):
    _inherit = "account.journal"

    def _pan_locked_activity(self, text, assets):
        summary = self.env._("Depreciation in a locked period")
        mine = [
            ("res_model", "=", "account.journal"),
            ("res_id", "=", self.id),
            ("summary", "=", summary),
        ]
        activities = (
            self.env["mail.activity"].with_context(active_test=False).search(mine)
        )
        # Done, and nothing new since: do not ask again.
        if text.split() in [html2plaintext(a.note or "").split() for a in activities]:
            return
        if waiting := activities.filtered("active")[:1]:
            waiting.note = text
            return
        users = self.env.ref("account.group_account_user").all_user_ids.filtered(
            lambda user: (
                user.active
                and user.id != SUPERUSER_ID
                and self.company_id in user.company_ids
            )
        )
        user = (self.env.user & users) or (assets.create_uid & users) or users
        if user:
            self.activity_schedule(
                "mail.mail_activity_data_todo",
                summary=summary,
                note=text,
                user_id=user[0].id,
            )
