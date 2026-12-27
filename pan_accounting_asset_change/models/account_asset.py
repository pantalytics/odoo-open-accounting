# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from datetime import timedelta
from itertools import pairwise

from dateutil.relativedelta import relativedelta

from odoo import Command, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import format_date

from odoo.addons.pan_accounting.locking import wait_for
from odoo.addons.pan_accounting.models.flow_fields import checked_values, refuse

from ..plan import Clock, Row, book, done, exact, fresh, move, split

DAY = timedelta(days=1)


class AccountAsset(models.Model):
    _inherit = "account.asset"

    pan_change_ids = fields.One2many(
        "pan.asset.change", "asset_id", string="Changes", readonly=True, copy=False
    )
    pan_on_hold = fields.Boolean("On Hold", readonly=True, copy=False)
    pan_increase_of_id = fields.Many2one(
        "account.asset",
        "Increase Of",
        readonly=True,
        copy=False,
        ondelete="restrict",
        index="btree_not_null",
        check_company=True,
    )
    pan_increase_ids = fields.One2many(
        "account.asset", "pan_increase_of_id", string="Value Increases", readonly=True
    )
    pan_increase_count = fields.Integer(compute="_compute_pan_increase_count")
    # The rows of plan.py. The settings of the asset cannot give them again after a change.
    pan_schedule = fields.Json(readonly=True, copy=False)
    pan_modified = fields.Boolean(compute="_compute_pan_modified")

    @api.depends("pan_increase_ids")
    def _compute_pan_increase_count(self):
        for asset in self:
            asset.pan_increase_count = len(asset.pan_increase_ids)

    @api.depends("pan_schedule")
    def _compute_pan_modified(self):
        for asset in self:
            asset.pan_modified = bool(asset.pan_schedule)

    def _pan_flow_fields(self):
        """See pan.flow.fields"""
        return {
            "pan_change_ids",
            "pan_on_hold",
            "pan_increase_of_id",
            "pan_increase_ids",
            "pan_schedule",
        }

    @api.model_create_multi
    def create(self, vals_list):
        return super().create(checked_values(self, vals_list))

    def write(self, vals):
        if not self.env.su and self._pan_flow_fields() & set(vals):
            refuse(self.env)
        return super().write(vals)

    # The lines ---------------------------------------------------------------------

    def _pan_clock(self):
        return Clock(per_day=self.days_calc)

    def _pan_regular_lines(self):
        """The depreciation, without what a change took off"""
        return self.depreciation_line_ids.filtered(
            lambda line: line.type == "depreciate" and not line.pan_change_id
        ).sorted(lambda line: (line.line_date, line.id))

    @api.model
    def _pan_load(self, values):
        return [Row.load(row) for row in values]

    def _pan_rows(self):
        """The lines, with the days that each of them is about"""
        self.ensure_one()
        lines = self._pan_regular_lines()
        rows = []
        if not lines:
            return rows
        first = self._get_depreciation_start_date(
            self._get_fy_info(self.date_start)["record"]
        )
        end = self._get_depreciation_stop_date(first)
        start = first
        for line in lines:
            begin = min(line.pan_date_from or start, line.line_date)
            stop = line.pan_date_to or line.line_date
            if line == lines[-1] and not line.pan_date_to and begin <= end < stop:
                stop = end
            rows.append(Row(begin, stop, line.line_date, line.amount))
            start = line.line_date + DAY
        return rows

    def _pan_period_end(self, day):
        if self.method_period == "month":
            return day + relativedelta(day=31)
        if self.method_period == "quarter":
            return day + relativedelta(months=-day.month % 3, day=31)
        return self._get_fy_info(day)["date_to"]

    def _pan_book(self, parts):
        return book(
            parts, self._pan_clock(), self._pan_period_end, self.currency_id.round
        )

    def _pan_split(self, rows, day):
        """The depreciation until a day is a line of its own, on the day before it. When
        that is locked, or before the asset itself, on the day."""
        last = day - DAY
        journal = self.profile_id.journal_id
        if last < self.date_start or self.company_id._get_violated_lock_dates(
            last, False, journal
        ):
            last = day
        return split(rows, day, self._pan_clock(), self.currency_id.round, last)

    def _pan_book_value(self, day):
        """What is left at the start of a day of what it was bought for, posted or not"""
        self.ensure_one()
        clock = self._pan_clock()
        parts = [
            (clock.at(row.start), clock.at(row.stop + DAY), exact(row.amount))
            for row in self._pan_rows()
        ]
        gone = self.currency_id.round(float(done(parts, clock.at(day))))
        taken = self.depreciation_line_ids.filtered(
            lambda line: line.pan_change_id and line.line_date <= day
        )
        return self.currency_id.round(
            self.purchase_value - gone - sum(taken.mapped("amount"))
        )

    def compute_depreciation_board(self):
        changed = self.filtered("pan_schedule")
        for asset in changed:
            asset._pan_remake(asset._pan_load(asset.pan_schedule["rows"]))
        return super(AccountAsset, self - changed).compute_depreciation_board()

    def _pan_remake(self, rows):
        """Make the lines that are not posted again. The first of them makes up for what
        is posted otherwise than planned."""
        self.ensure_one()
        lines = self._pan_regular_lines()
        posted = lines.filtered(lambda line: line._pan_is_posted())
        last = max(posted.mapped("line_date"), default=None)
        # A decrease that is posted can come after a line that is not
        (lines - posted).with_context(allow_asset_line_update=True).unlink()
        currency = self.currency_id
        planned, booked = 0.0, sum(posted.mapped("amount"))
        todo = []
        for row in rows:
            planned += row.amount
            if last and row.day <= last:
                continue
            amount = currency.round(planned - booked)
            if not amount:
                continue
            booked += amount
            start = max(row.start, last + DAY) if last else row.start
            start = min(start, row.stop)
            todo.append(
                {
                    "asset_id": self.id,
                    "name": self._get_depreciation_entry_name(
                        len(posted) + len(todo) + 1
                    ),
                    "amount": amount,
                    "line_date": row.day,
                    "line_days": (row.stop - start).days + 1,
                    "pan_date_from": start,
                    "pan_date_to": row.stop,
                }
            )
        self.env["account.asset.line"].create(todo)
        self._pan_chain_lines()

    def _pan_chain_lines(self):
        """OCA's reports read the value on a day from the line of that day, and a line has
        it from the one before."""
        Line = self.env["account.asset.line"]
        lines = self.depreciation_line_ids.filtered(
            lambda line: line.type == "depreciate"
        ).sorted(lambda line: (line.line_date, line.id))
        for previous, line in pairwise([Line, *lines]):
            if line.previous_id != previous:
                line.with_context(allow_asset_line_update=True).previous_id = previous
        for name in ("depreciated_value", "remaining_value"):
            self.env.add_to_compute(Line._fields[name], lines)

    # Changes -----------------------------------------------------------------------

    def _pan_last_change(self):
        """The one that can be undone"""
        return (
            self.sudo()
            .pan_change_ids.filtered(lambda change: change.state == "done")
            .sorted("id")[-1:]
            .sudo(False)
        )

    def _pan_family(self):
        """The asset, and what its value was increased with"""
        family, level = self.browse(), self
        while level:
            family |= level
            level = level.pan_increase_ids - family
        return family

    def _pan_check_open_day(self, day):
        journal = self.profile_id.journal_id
        if self.company_id._get_violated_lock_dates(day, False, journal):
            raise UserError(
                self.env._(
                    "%s is in a locked period. Choose a later date.",
                    format_date(self.env, day),
                )
            )

    def _pan_last_posted(self):
        """The last day that is posted"""
        lines = self.depreciation_line_ids.filtered(
            lambda line: line.type != "create" and line._pan_is_posted()
        )
        return max(lines.mapped("line_date"), default=None)

    def _pan_check_change(self, day):
        self.ensure_one()
        name = self.display_name
        if self.state != "open":
            raise UserError(self.env._("%s is not running.", name))
        if day < self.date_start:
            raise UserError(
                self.env._(
                    "%(asset)s starts on %(date)s. Choose a later date.",
                    asset=name,
                    date=format_date(self.env, self.date_start),
                )
            )
        last = self._pan_last_posted()
        if last and day <= last:
            raise UserError(
                self.env._(
                    "Depreciation of %(asset)s is posted up to %(date)s. Choose a later "
                    "date.",
                    asset=name,
                    date=format_date(self.env, last),
                )
            )
        change = self._pan_last_change()
        if change and day < change.date:
            raise UserError(
                self.env._(
                    "%(asset)s was changed on %(date)s. Choose a later date.",
                    asset=name,
                    date=format_date(self.env, change.date),
                )
            )
        self._pan_check_open_day(day)

    def _pan_modify(self, change_type, day, note=False, **values):
        """Change the asset from a day on. The one way in, for the window and for others.
        `resume`: the first day after a pause. `stop`, `value` and `salvage`: what they
        are from that day on. `account`: the other side of a change in value."""
        self.ensure_one()
        self.check_access("write")
        wait_for(self._pan_family())
        self.invalidate_recordset()
        self._pan_check_open_day(day)
        change = self._pan_change(change_type, day, note, **values)
        self.message_post(body=change._pan_message())
        return change

    def _pan_change(self, change_type, day, note, parent=None, **values):
        self._pan_check_change(day)
        if self.pan_on_hold != (change_type == "resume"):
            raise UserError(
                self.env._("%s is on hold. Resume it first.", self.display_name)
                if self.pan_on_hold
                else self.env._("%s is not on hold.", self.display_name)
            )
        rows = self._pan_rows()
        before = {
            "vals": {
                "state": self.state,
                "method_number": self.method_number,
                "method_end": fields.Date.to_string(self.method_end) or False,
                "salvage_value": self.salvage_value,
                "pan_on_hold": self.pan_on_hold,
                "pan_schedule": self.pan_schedule or False,
            },
            "rows": [row.dump() for row in rows],
        }
        book_value = self._pan_book_value(day)
        change = (
            self.env["pan.asset.change"]
            .sudo()
            .create(
                {
                    "asset_id": self.id,
                    "change_type": change_type,
                    "date": day,
                    "note": note,
                    "parent_id": parent.id if parent else False,
                    "before": before,
                    "value_before": book_value,
                    "value_after": book_value,
                    "salvage_before": self.salvage_value,
                    "end_before": self._pan_stop(rows),
                }
            )
        )
        getattr(self, f"_pan_{change_type}")(change, rows, **values)
        change.write(
            {
                "salvage_after": self.salvage_value,
                "end_after": not self.pan_on_hold and self._pan_stop(self._pan_rows()),
            }
        )
        return change.sudo(False)

    @api.model
    def _pan_stop(self, rows):
        return rows[-1].stop if rows else False

    def _pan_set_rows(self, rows):
        """These are the lines from now on. The settings on the form follow them."""
        self.sudo().pan_schedule = {"rows": [row.dump() for row in rows]}
        self._pan_remake(rows)
        if not rows or self.pan_on_hold:
            return
        first, stop = rows[0].start, rows[-1].stop
        if self.method_time == "number":
            self.method_number = len(rows)
            return
        years = stop.year + 1 - first.year
        for number in (years - 1, years):
            if number and first + relativedelta(years=number, days=-1) == stop:
                self.write({"method_number": number, "method_end": False})
                return
        if stop > self.date_start:
            self.write({"method_number": 0, "method_end": stop})

    def _pan_followers(self):
        """The increases that go along with a pause and a new ending date"""
        return self.pan_increase_ids.filtered(lambda asset: asset.state == "open")

    def _pan_pause(self, change, rows, resume=None):
        day = change.date
        before, parts = self._pan_split(rows, day)
        if not parts:
            raise UserError(
                self.env._(
                    "Nothing is left to depreciate of %(asset)s on %(date)s.",
                    asset=self.display_name,
                    date=format_date(self.env, day),
                )
            )
        if resume:
            clock = self._pan_clock()
            # From a day in an earlier pause: only what comes after that one moves
            start = max(day, clock.day(parts[0][0]))
            if resume <= start:
                raise UserError(
                    self.env._("Resume after %s.", format_date(self.env, start))
                )
            before += self._pan_book(move(parts, start, resume, clock))
            change.date_resume = resume
        else:
            self.sudo().pan_on_hold = True
        self._pan_set_rows(before)
        for asset in self._pan_followers().filtered(lambda a: not a.pan_on_hold):
            asset._pan_change("pause", day, change.note, parent=change, resume=resume)

    def _pan_resume(self, change, rows):
        pause = (
            self.sudo()
            .pan_change_ids.filtered(
                lambda c: c.state == "done" and c.change_type == "pause" and c != change
            )
            .sorted("id")[-1:]
        )
        clock, day = self._pan_clock(), change.date
        _before, parts = self._pan_split(
            self._pan_load(pause.before["rows"]), pause.date
        )
        start = max(pause.date, clock.day(parts[0][0]))
        if day <= start:
            raise UserError(
                self.env._("Resume after %s.", format_date(self.env, start))
            )
        self.sudo().pan_on_hold = False
        self._pan_set_rows(rows + self._pan_book(move(parts, start, day, clock)))
        for child in pause.child_ids.filtered(lambda c: c.state == "done"):
            asset = child.asset_id.sudo(False)
            if asset.pan_on_hold and asset._pan_last_change() == child:
                asset._pan_change("resume", day, change.note, parent=change)

    def _pan_reevaluate(
        self, change, rows, stop=None, value=None, salvage=None, account=None
    ):
        currency, day = self.currency_id, change.date
        sign = -1 if self.purchase_value < 0 else 1

        def compare(one, other):
            return sign * currency.compare_amounts(one, other)

        now = change.value_before
        value = now if value is None else currency.round(value)
        salvage = self.salvage_value if salvage is None else currency.round(salvage)
        stop = stop or change.end_before
        own = value if compare(value, now) < 0 else now
        if (
            compare(salvage, 0) < 0
            or compare(value, 0) < 0
            or compare(salvage, own) > 0
        ):
            raise UserError(
                self.env._(
                    "The salvage value is between zero and the value of the asset "
                    "itself, %s.",
                    currency.format(own),
                )
            )
        longer = stop != change.end_before
        if not (longer or compare(value, now) or compare(salvage, self.salvage_value)):
            raise UserError(self.env._("Nothing changes."))
        if compare(value, now) and not account:
            raise UserError(self.env._("Choose the counterpart account."))
        before, parts = self._pan_split(rows, day)
        start = max(day, self._pan_clock().day(parts[0][0])) if parts else day
        if (compare(own, salvage) or compare(value, now) > 0) and (
            not stop or stop < start
        ):
            raise UserError(
                self.env._(
                    "Choose an ending date after %s.", format_date(self.env, start)
                )
            )
        change.value_after = value
        if compare(value, now) > 0:
            self._pan_increase(
                change, start, stop, currency.round(value - now), account
            )
        if longer or compare(own, now) or compare(salvage, self.salvage_value):
            if compare(salvage, self.salvage_value):
                self.salvage_value = salvage
                self.depreciation_line_ids.filtered(
                    lambda line: line.type == "create"
                ).amount = self.depreciation_base
            if compare(own, now):
                self._pan_decrease(change, currency.round(now - own), account)
            self._pan_set_rows(before + self._pan_fresh(own, salvage, start, stop))
            if currency.is_zero(own - salvage) and all(
                line._pan_is_posted() for line in self._pan_regular_lines()
            ):
                self.state = "close"
        if longer:
            for asset in self._pan_followers() - change.increase_asset_id:
                asset._pan_change(
                    "reevaluate", day, change.note, parent=change, stop=stop
                )

    def _pan_fresh(self, value, salvage, start, stop):
        """The rows for a value from a day until another, by the method of the asset"""
        return self._pan_book(
            fresh(
                self.method,
                self.method_progress_factor,
                value,
                salvage,
                start,
                stop,
                self._pan_clock(),
                lambda day: self._get_fy_info(day)["date_to"],
            )
        )

    def _pan_change_move(self, change, asset, text, debit, credit, amount):
        """One entry for a change in value. `asset` is what the entry is of."""
        profile = self.profile_id
        entry = (
            self.env["account.move"]
            .with_context(allow_asset=True, skip_asset_creation_on_post=True)
            .create(
                {
                    "company_id": self.company_id.id,
                    "date": change.date,
                    "ref": f"{self.name} - {text}",
                    "journal_id": profile.journal_id.id,
                    "line_ids": [
                        Command.create(
                            {
                                "name": self.name,
                                "account_id": account.id,
                                "partner_id": self.partner_id.id,
                                "asset_id": asset.id,
                                "debit": max(balance, 0.0),
                                "credit": max(-balance, 0.0),
                                "analytic_distribution": account
                                not in (
                                    profile.account_asset_id,
                                    profile.account_depreciation_id,
                                )
                                and self.analytic_distribution,
                            }
                        )
                        for account, balance in ((debit, amount), (credit, -amount))
                    ],
                }
            )
        )
        entry.line_ids._pan_set_no_cash()
        entry.action_post()
        change.move_id = entry
        return entry

    def _pan_decrease(self, change, amount, account):
        """What is taken off is depreciation, in one time"""
        text = self.env._("Value Decrease")
        entry = self._pan_change_move(
            change, self, text, account, self.profile_id.account_depreciation_id, amount
        )
        line = self.env["account.asset.line"].create(
            {
                "asset_id": self.id,
                "name": text,
                "amount": amount,
                "line_date": change.date,
            }
        )
        line.sudo().pan_change_id = change
        line.move_id = entry

    def _pan_increase(self, change, start, stop, amount, account):
        """What is added is an asset of its own, that ends with this one"""
        profile, text = self.profile_id, self.env._("Value Increase")
        asset = self.create(
            {
                "name": f"{self.name} - {text}",
                "code": self.code,
                "profile_id": profile.id,
                "company_id": self.company_id.id,
                "purchase_value": amount,
                "salvage_value": 0.0,
                "date_start": change.date,
                "partner_id": self.partner_id.id,
                "analytic_distribution": self.analytic_distribution,
                "group_ids": [Command.set(self.group_ids.ids)],
                "method": self.method,
                "method_progress_factor": self.method_progress_factor,
                "method_period": self.method_period,
                "method_time": self.method_time,
                "method_number": 0,
                "method_end": max(stop, change.date + DAY),
                "days_calc": self.days_calc,
                "use_leap_years": self.use_leap_years,
                "prorata": True,
            }
        )
        asset.sudo().pan_increase_of_id = self
        change.increase_asset_id = asset
        entry = self._pan_change_move(
            change, asset, text, profile.account_asset_id, account, amount
        )
        asset.depreciation_line_ids.move_id = entry
        asset.state = "open"
        asset._pan_set_rows(asset._pan_fresh(amount, 0.0, start, stop))

    # What else happens to an asset -----------------------------------------------------

    def set_to_draft(self):
        for asset in self:
            if asset.pan_schedule:
                raise UserError(
                    self.env._(
                        "%s was modified. Undo that first, or modify it again.",
                        asset.display_name,
                    )
                )
        return super().set_to_draft()

    def action_pan_modify(self):
        self.ensure_one()
        return {
            "name": self.env._("Modify"),
            "type": "ir.actions.act_window",
            "res_model": "pan.asset.modify",
            "view_mode": "form",
            "target": "new",
            "context": {"default_asset_id": self.id},
        }

    def action_pan_increases(self):
        self.ensure_one()
        return self.pan_increase_ids._get_records_action(
            name=self.env._("Value Increases")
        )
