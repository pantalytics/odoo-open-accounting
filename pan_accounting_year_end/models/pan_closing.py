# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import SQL, format_date

from odoo.addons.pan_accounting.models.flow_fields import defaults_given

# What the checks said on the day of the closing, and what closing itself writes
FIXED = (
    "state",
    "closed_by_id",
    "closed_on",
    "lock_before",
    "tax_lock_before",
    "lock_set",
    "tax_lock_set",
)
PERIOD = ("company_id", "kind", "day")


class PanClosing(models.Model):
    _name = "pan.closing"
    _description = "Period Closing"
    _inherit = ["mail.thread", "mail.activity.mixin"]
    _order = "date_to desc, date_from, id desc"
    _check_company_auto = True

    company_id = fields.Many2one(
        "res.company", required=True, default=lambda self: self.env.company, index=True
    )
    kind = fields.Selection(
        [("month", "Month"), ("quarter", "Quarter"), ("year", "Fiscal Year")],
        string="Period",
        required=True,
        default="month",
    )
    day = fields.Date(
        string="Day in the Period",
        required=True,
        compute="_compute_day",
        store=True,
        readonly=False,
        precompute=True,
    )
    date_from = fields.Date(
        string="From", compute="_compute_dates", store=True, precompute=True
    )
    date_to = fields.Date(
        string="To", compute="_compute_dates", store=True, precompute=True, index=True
    )
    state = fields.Selection(
        [("open", "Open"), ("review", "In Review"), ("closed", "Closed")],
        string="Status",
        required=True,
        default="open",
        readonly=True,
        copy=False,
        tracking=True,
    )
    check_ids = fields.One2many(
        "pan.closing.check", "closing_id", string="Checks", copy=False
    )
    open_count = fields.Integer(string="To Review", compute="_compute_counts")
    anomaly_count = fields.Integer(string="Anomalies", compute="_compute_counts")
    # Closing is one role up: who reviewed sees who is next
    waits_for = fields.Char(string="Waiting for", compute="_compute_waits_for")
    closed_by_id = fields.Many2one(
        "res.users", string="Closed by", readonly=True, copy=False
    )
    closed_on = fields.Datetime(readonly=True, copy=False)
    # The lock dates that closing moved, to be able to put them back
    lock_before = fields.Date(readonly=True, copy=False)
    tax_lock_before = fields.Date(readonly=True, copy=False)
    lock_set = fields.Boolean(readonly=True, copy=False)
    tax_lock_set = fields.Boolean(readonly=True, copy=False)

    _period_once = models.UniqueIndex(
        "(company_id, date_from, date_to)",
        "There is a closing for this period already.",
    )

    @api.depends("kind", "company_id")
    def _compute_day(self):
        """The last period that is over"""
        today = fields.Date.context_today(self)
        for closing in self:
            if closing.kind == "year" and closing.company_id:
                closing.day = closing.company_id._origin._pan_fiscal_year(today, -1)[
                    "date_to"
                ]
            else:
                months = 3 if closing.kind == "quarter" else 1
                closing.day = today - relativedelta(months=months)

    @api.depends("kind", "day", "company_id")
    def _compute_dates(self):
        for closing in self:
            if closing.day and closing.company_id:
                closing.date_from, closing.date_to = closing._pan_period()
            else:
                closing.date_from = closing.date_to = False

    def _pan_period(self):
        year = self.company_id._origin._pan_fiscal_year(self.day)
        if self.kind == "year":
            return year["date_from"], year["date_to"]
        start = fields.Date.start_of(self.day, "month")
        if self.kind == "month":
            return start, fields.Date.end_of(start, "month")
        first = year["date_from"]
        # The quarters of the fiscal year, unless that does not start with a month
        if first.day != 1:
            return (
                fields.Date.start_of(self.day, "quarter"),
                fields.Date.end_of(self.day, "quarter"),
            )
        months = (start.year - first.year) * 12 + start.month - first.month
        start = first + relativedelta(months=months // 3 * 3)
        end = start + relativedelta(months=3, days=-1)
        return start, min(end, max(year["date_to"], start))

    @api.depends("kind", "date_from", "date_to")
    def _compute_display_name(self):
        for closing in self:
            start, end = closing.date_from, closing.date_to
            if not start or not end:
                closing.display_name = self.env._("New")
            elif closing.kind == "month":
                closing.display_name = format_date(
                    self.env, start, date_format="MMMM yyyy"
                )
            elif start.day == 1 and start.month == 1 and end.month == 12:
                closing.display_name = str(start.year)
            else:
                closing.display_name = (
                    f"{format_date(self.env, start)} - {format_date(self.env, end)}"
                )

    @api.depends("check_ids.status")
    def _compute_counts(self):
        for closing in self:
            states = closing.check_ids.mapped("status")
            closing.open_count = states.count("todo")
            closing.anomaly_count = states.count("anomaly")

    @api.depends("state")
    def _compute_waits_for(self):
        self.waits_for = self.env.ref("account.group_account_manager").sudo().name

    def _pan_family(self):
        """The company with its branches: the lock dates of a company go for them too."""
        self.ensure_one()
        company = self.company_id._origin or self.company_id
        return self.env["res.company"].sudo().search([("id", "child_of", company.id)])

    # --- What may change, and when ----------------------------------------------------

    @api.model_create_multi
    def create(self, vals_list):
        for vals in [*vals_list, defaults_given(self)]:
            if vals.get("state", "open") != "open" or set(FIXED[1:]) & set(vals):
                raise UserError(self.env._("A closing starts open."))
        closings = super().create(vals_list)
        closings._pan_sync_checks()
        return closings

    def write(self, vals):
        if set(FIXED) & set(vals):
            raise UserError(self.env._("Use the buttons of the closing."))
        if any(closing.state == "closed" for closing in self) and set(vals) & {
            *PERIOD,
            "check_ids",
        }:
            raise UserError(self.env._("A closed period does not change."))
        result = super().write(vals)
        if set(PERIOD) & set(vals):
            self._pan_sync_checks()
        return result

    @api.ondelete(at_uninstall=False)
    def _unlink_except_closed(self):
        if any(closing.state == "closed" for closing in self):
            raise UserError(self.env._("Reopen the closing first."))

    def _pan_set(self, vals):
        """The only way to a next status"""
        return super().write(vals)

    # --- Checks -----------------------------------------------------------------------

    def _pan_sync_checks(self):
        """The checks of the list that are about this kind of period, and of which the app
        is there. One that was looked at stays, also when it left the list."""
        Template = self.env["pan.closing.template"].sudo()
        Check = self.env["pan.closing.check"].sudo()
        languages = [code for code, _name in self.env["res.lang"].get_installed()]
        for closing in self.filtered(lambda closing: closing.state != "closed"):
            family = closing._pan_family()
            templates = Template.search(
                [
                    (f"for_{closing.kind}", "=", True),
                    ("company_id", "in", (False, *closing.company_id.parent_ids.ids)),
                ]
            ).filtered(
                lambda template, closing=closing, family=family: (
                    not template.code
                    or closing._pan_run(template.code, family) is not None
                )
            )
            checks = closing.check_ids.sudo()
            checks.filtered(
                lambda check, templates=templates: (
                    check.template_id
                    and check.template_id not in templates
                    and not check.decision
                    and not check.note
                )
            ).unlink()
            checks = checks.exists()
            for template in templates - checks.template_id:
                check = Check.create(
                    {
                        "closing_id": closing.id,
                        "template_id": template.id,
                        "code": template.code,
                        "sequence": template.sequence,
                        "name": template.name,
                    }
                )
                for code in languages:
                    check.with_context(lang=code).name = template.with_context(
                        lang=code
                    ).name

    def _pan_run(self, code, family=None):
        """What a check finds now. None: its app is not there, or it is not about this
        company. Otherwise a dict, with a count of 0 when there is nothing to do."""
        self.ensure_one()
        method = getattr(self, f"_pan_check_{code}", None)
        if not method or not self.date_to:
            return None
        return method(family or self._pan_family())

    def action_refresh(self):
        self._pan_sync_checks()

    # --- Steps ------------------------------------------------------------------------

    def _pan_need(self, group, text):
        user = self.env.user
        if not user.has_group(group) or self.company_id - user.company_ids:
            raise AccessError(text)

    def _pan_serialize(self):
        """Two people at once: the second one waits, and sees what the first one did."""
        self.ensure_one()
        self.flush_recordset()
        self.env.cr.execute(
            SQL("SELECT id FROM pan_closing WHERE id = %s FOR UPDATE", self.id)
        )
        self.invalidate_recordset()

    def action_review(self):
        self._pan_need(
            "account.group_account_user", self.env._("Only a bookkeeper can do this.")
        )
        for closing in self:
            closing._pan_serialize()
            if closing.state == "open":
                closing._pan_sync_checks()
                closing._pan_set({"state": "review"})

    def action_open(self):
        self._pan_need(
            "account.group_account_user", self.env._("Only a bookkeeper can do this.")
        )
        for closing in self:
            closing._pan_serialize()
            if closing.state == "review":
                closing._pan_set({"state": "open"})

    def action_close(self):
        self.ensure_one()
        self._pan_need(
            "account.group_account_manager",
            self.env._("Closing is for the administrator of Accounting."),
        )
        self._pan_sync_checks()
        return self._pan_dialog("pan.closing.close", self.env._("Close Period"))

    def action_reopen(self):
        self.ensure_one()
        self._pan_need(
            "account.group_account_manager",
            self.env._("Reopening is for the administrator of Accounting."),
        )
        self._pan_check_reopen()
        return self._pan_dialog("pan.closing.reopen", self.env._("Reopen Period"))

    def _pan_dialog(self, model, name):
        return {
            "type": "ir.actions.act_window",
            "name": name,
            "res_model": model,
            "view_mode": "form",
            "target": "new",
            "context": {**self.env.context, "default_closing_id": self.id},
        }

    def _pan_close(self, lock, tax_lock):
        self._pan_need(
            "account.group_account_manager",
            self.env._("Closing is for the administrator of Accounting."),
        )
        self._pan_serialize()
        if self.state == "closed":
            raise UserError(self.env._("This period is closed already."))
        today = fields.Date.context_today(self)
        if self.date_to >= today:
            raise UserError(self.env._("This period is not over yet."))
        company = self.company_id
        # A date only moves forward, and Community's own rules stay in force
        dates = {
            name: company[name]
            for wanted, name in (
                (lock, "fiscalyear_lock_date"),
                (tax_lock, "tax_lock_date"),
            )
            if wanted and (not company[name] or company[name] < self.date_to)
        }
        if dates:
            self._pan_move_locks(dict.fromkeys(dates, self.date_to))
        # With the lock dates that were set just now
        self.check_ids.invalidate_recordset()
        for check in self.check_ids:
            check._pan_keep()
        self._pan_set(
            {
                "state": "closed",
                "closed_by_id": self.env.uid,
                "closed_on": fields.Datetime.now(),
                "lock_before": dates.get("fiscalyear_lock_date"),
                "tax_lock_before": dates.get("tax_lock_date"),
                "lock_set": "fiscalyear_lock_date" in dates,
                "tax_lock_set": "tax_lock_date" in dates,
            }
        )
        left = self.check_ids.filtered(lambda c: c.status in ("todo", "anomaly"))
        if left:
            self.message_post(
                body=self.env._(
                    "Closed with these open: %s.", ", ".join(left.mapped("name"))
                )
            )

    def _pan_move_locks(self, dates):
        """Through the dialog of Lock Dates, with its rules"""
        wizard = (
            self.env["account.update.lock_date"]
            .with_company(self.company_id)
            .with_context(
                allowed_company_ids=[
                    self.company_id.id,
                    *(self.env.companies - self.company_id).ids,
                ]
            )
            .create({})
        )
        wizard.write(dates)
        wizard.execute()

    def _pan_check_reopen(self):
        self.ensure_one()
        if self.state != "closed":
            raise UserError(self.env._("This period is not closed."))
        hard = self.company_id.user_hard_lock_date
        if hard and hard >= self.date_to:
            raise UserError(
                self.env._(
                    "Everything until %s is under the hard lock date.",
                    format_date(self.env, hard),
                )
            )
        # A year that is closed says that its months are
        later = self.search(
            [
                ("id", "!=", self.id),
                ("company_id", "=", self.company_id.id),
                ("state", "=", "closed"),
                "|",
                ("date_to", ">", self.date_to),
                "&",
                ("date_to", "=", self.date_to),
                ("date_from", "<", self.date_from),
            ],
            limit=1,
        )
        if later:
            raise UserError(self.env._("Reopen %s first.", later.display_name))

    def _pan_reopen(self, reason):
        self._pan_need(
            "account.group_account_manager",
            self.env._("Reopening is for the administrator of Accounting."),
        )
        self._pan_serialize()
        self._pan_check_reopen()
        # Only what this closing locked, and what nobody moved since
        dates = {
            name: before
            for was_set, name, before in (
                (self.lock_set, "fiscalyear_lock_date", self.lock_before),
                (self.tax_lock_set, "tax_lock_date", self.tax_lock_before),
            )
            if was_set and self.company_id[name] == self.date_to
        }
        if dates:
            self._pan_move_locks(dates)
        self._pan_set(
            {
                "state": "open",
                "closed_by_id": False,
                "closed_on": False,
                "lock_set": False,
                "tax_lock_set": False,
                "lock_before": False,
                "tax_lock_before": False,
            }
        )
        self.message_post(body=self.env._("Reopened: %s", reason))
        self._pan_sync_checks()

    def action_year_file(self):
        self.ensure_one()
        action = self.env["ir.actions.act_window"]._for_xml_id(
            "pan_accounting_year_end.pan_year_report_action"
        )
        family = self._pan_family() & self.env.user.company_ids
        return {
            **action,
            "context": {
                "default_date_to": self.date_to,
                "default_company_ids": family.ids,
                "allowed_company_ids": family.ids,
            },
        }
