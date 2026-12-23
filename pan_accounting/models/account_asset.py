# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

import calendar
from collections import defaultdict

from odoo import SUPERUSER_ID, models
from odoo.tools import html2plaintext


class AccountAsset(models.Model):
    _inherit = "account.asset"

    def _get_fy_duration_factor(self, entry, firstyear):
        """A first year in months, and the first month in days, as the amount per month is
        the same all year. OCA took days for the year: 1200 a year from 1 February on was
        98.08 in February and 100 in the months after it."""
        if not self.prorata or self.days_calc or self.use_leap_years:
            return super()._get_fy_duration_factor(entry, firstyear)
        start = entry["fy"].date_from
        end = entry["date_stop"]
        if firstyear and self.date_start > start:
            start = self.date_start
        month = calendar.monthrange(start.year, start.month)[1]
        months = (end.year - start.year) * 12 + end.month - start.month
        return (months + (month - start.day + 1) / month) / 12

    def _compute_entries(self, date_end, check_triggers=False):
        """Post Depreciation, by hand or at night, leaves a locked period alone and says so.
        Odoo would book the entry on the first open day, and nobody would know."""
        self = self.with_context(pan_skip_locked=True)
        moves, errors = super()._compute_entries(date_end, check_triggers)
        waiting = self.env["account.asset.line"].search(
            [
                ("asset_id", "in", self.ids),
                ("type", "=", "depreciate"),
                ("init_entry", "=", False),
                ("line_date", "<=", date_end),
                ("move_check", "=", False),
            ]
        )
        locked = waiting.filtered(lambda line: line._pan_locked())
        for text in locked._pan_tell_locked():
            errors += "\n" + text
        return moves, errors


class AccountAssetLine(models.Model):
    _inherit = "account.asset.line"

    def _pan_locked(self):
        journal = self.asset_id.profile_id.journal_id
        return bool(
            self.company_id._get_violated_lock_dates(self.line_date, False, journal)
        )

    def create_move(self):
        if self.env.context.get("pan_skip_locked"):
            self = self.filtered(lambda line: not line._pan_locked())
        return super().create_move()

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
