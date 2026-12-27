# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""Community obeys an exception to a lock date, and has no button to make one."""

from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import format_date

from odoo.addons.account.models.company import SOFT_LOCK_DATE_FIELDS

DURATIONS = {
    "5m": timedelta(minutes=5),
    "15m": timedelta(minutes=15),
    "1h": timedelta(hours=1),
    "24h": timedelta(hours=24),
}


class AccountLockException(models.Model):
    _inherit = "account.lock_exception"

    valid_for = fields.Char(compute="_compute_valid_for")

    @api.depends("user_id")
    def _compute_valid_for(self):
        for exception in self:
            exception.valid_for = exception.user_id.name or self.env._("Everybody")

    def action_pan_revoke(self):
        """Revoke, with a word in the log as for making one"""
        for exception in self:
            company = exception.company_id
            if company not in self.env.user.company_ids:
                raise AccessError(
                    self.env._("You have no access to %s.", company.sudo().name)
                )
            if exception.state != "active":
                continue
            exception.action_revoke()
            company.sudo().message_post(
                body=self.env._(
                    "%(exception)s for %(user)s revoked.",
                    exception=exception._get_html_link(title=self.env._("Exception")),
                    user=exception.valid_for,
                )
            )
        return self.env["account.update.lock_date"]._pan_open()


class AccountUpdateLockDate(models.TransientModel):
    _inherit = "account.update.lock_date"

    exception_ids = fields.Many2many(
        "account.lock_exception", string="Exceptions", compute="_compute_exception_ids"
    )

    @api.depends("company_id")
    def _compute_exception_ids(self):
        for wizard in self:
            wizard.exception_ids = self.env["account.lock_exception"].search(
                [("company_id", "=", wizard.company_id.id), ("state", "=", "active")],
                order="id desc",
            )

    def _pan_open(self):
        """The dialog again, with the dates that were typed but not saved yet"""
        wizard = self or self.browse(self.env.context.get("lock_wizard_id")).exists()
        action = self.env["ir.actions.act_window"]._for_xml_id(
            "account_lock_date_update.account_update_lock_date_act_window"
        )
        return {**action, "res_id": wizard.id}

    def action_add_exception(self):
        self.ensure_one()
        self._check_execute_allowed()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Add Exception"),
            "res_model": "pan.lock.exception",
            "view_mode": "form",
            "target": "new",
            "context": {
                "default_company_id": self.company_id.id,
                "lock_wizard_id": self.id,
            },
        }

    def execute(self):
        """The OCA writes every date, and Community makes the exceptions of every date
        that is written anew: with another maker and another start."""
        self = self.with_context(pan_changed_locks_only=True)
        return super().execute()


class ResCompany(models.Model):
    _inherit = "res.company"

    def write(self, vals):
        if self.env.context.get("pan_changed_locks_only"):
            vals = {
                name: value
                for name, value in vals.items()
                if name not in SOFT_LOCK_DATE_FIELDS
                or any(
                    company[name] != fields.Date.to_date(value or False)
                    for company in self
                )
            }
        return super().write(vals)


class PanLockException(models.TransientModel):
    _name = "pan.lock.exception"
    _description = "Add Lock Date Exception"
    _inherit = ["pan.own.source"]

    company_id = fields.Many2one(
        "res.company", required=True, default=lambda self: self.env.company
    )
    lock_date_field = fields.Selection(
        [
            ("sale_lock_date", "Sales Lock Date"),
            ("purchase_lock_date", "Purchase Lock Date"),
            ("tax_lock_date", "Tax Return Lock Date"),
            ("fiscalyear_lock_date", "Global Lock Date"),
        ],
        "Exception to",
        required=True,
    )
    company_lock_date = fields.Date(
        "Lock Date Now", compute="_compute_company_lock_date"
    )
    lock_date = fields.Date("Lock Date During Exception")
    scope = fields.Selection(
        [("user", "One User"), ("everybody", "Everybody")],
        "For",
        required=True,
        default="user",
    )
    user_id = fields.Many2one(
        "res.users",
        "User",
        default=lambda self: self.env.user,
        domain="[('share', '=', False), ('company_ids', 'in', company_id)]",
    )
    duration = fields.Selection(
        [
            ("5m", "5 Minutes"),
            ("15m", "15 Minutes"),
            ("1h", "1 Hour"),
            ("24h", "24 Hours"),
            ("until", "Until a Moment"),
            ("forever", "Until Revoked"),
        ],
        required=True,
        default="1h",
    )
    end_datetime = fields.Datetime("Until")
    reason = fields.Char(required=True)

    @api.depends("company_id", "lock_date_field")
    def _compute_company_lock_date(self):
        for wizard in self:
            name = wizard.lock_date_field
            wizard.company_lock_date = name and wizard.company_id[name]

    def _check(self):
        self.ensure_one()
        user, company = self.env.user, self.company_id
        if (
            not user.has_group("account.group_account_manager")
            or company not in user.company_ids
        ):
            raise AccessError(
                self.env._("An exception is for the administrator of Accounting.")
            )
        now = self.company_lock_date
        if not now:
            raise UserError(self.env._("This lock date is not set."))
        hard = company.user_hard_lock_date
        if hard and hard >= now:
            raise UserError(
                self.env._(
                    "Everything until %s is under the hard lock date, that has no "
                    "exceptions.",
                    format_date(self.env, hard),
                )
            )
        if self.lock_date and self.lock_date >= now:
            raise UserError(
                self.env._(
                    "The lock date during the exception has to be before %s.",
                    format_date(self.env, now),
                )
            )
        if self.scope == "user" and (
            not self.user_id or company not in self.user_id.sudo().company_ids
        ):
            raise UserError(self.env._("Choose a user of %s.", company.name))
        if self.duration == "until" and (
            not self.end_datetime or self.end_datetime <= fields.Datetime.now()
        ):
            raise UserError(self.env._("Choose a moment that is still to come."))

    def action_add(self):
        self._check()
        end = self.end_datetime if self.duration == "until" else False
        if self.duration in DURATIONS:
            end = fields.Datetime.now() + DURATIONS[self.duration]
        self.env["account.lock_exception"].create(
            {
                "company_id": self.company_id.id,
                "user_id": self.user_id.id if self.scope == "user" else False,
                "lock_date_field": self.lock_date_field,
                "lock_date": self.lock_date,
                "end_datetime": end,
                "reason": self.reason,
            }
        )
        return self.env["account.update.lock_date"]._pan_open()
