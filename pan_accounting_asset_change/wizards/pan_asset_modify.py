# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from datetime import timedelta

from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import UserError


class PanAssetModify(models.TransientModel):
    _name = "pan.asset.modify"
    _description = "Modify an Asset"
    _inherit = ["pan.own.source"]
    _pan_source = "asset_id"
    _check_company_auto = True

    asset_id = fields.Many2one("account.asset", required=True, readonly=True)
    company_id = fields.Many2one(related="asset_id.company_id")
    currency_id = fields.Many2one(related="company_id.currency_id")
    on_hold = fields.Boolean(related="asset_id.pan_on_hold")
    change_type = fields.Selection(
        [("pause", "Pause"), ("reevaluate", "Re-evaluate")],
        string="Change",
        default="pause",
        required=True,
    )
    date = fields.Date(
        compute="_compute_date", store=True, readonly=False, required=True
    )
    date_resume = fields.Date("Resume From")
    date_end = fields.Date(
        "Ending Date", compute="_compute_values", store=True, readonly=False
    )
    months = fields.Integer(
        "Remaining Months", compute="_compute_months", store=True, readonly=False
    )
    book_value = fields.Monetary("Current Book Value", compute="_compute_book_value")
    value = fields.Monetary(
        "New Book Value", compute="_compute_values", store=True, readonly=False
    )
    salvage_value = fields.Monetary(
        compute="_compute_values", store=True, readonly=False
    )
    decrease = fields.Monetary("Value Decrease", compute="_compute_difference")
    increase = fields.Monetary("Value Increase", compute="_compute_difference")
    account_id = fields.Many2one(
        "account.account",
        "Counterpart Account",
        compute="_compute_account_id",
        store=True,
        readonly=False,
        domain="[('account_type', 'not in', ('asset_receivable', 'liability_payable'))]",
        check_company=True,
    )
    note = fields.Text()
    # The last change when the window was opened
    seen_change_id = fields.Many2one(
        "pan.asset.change", compute="_compute_seen_change_id", store=True
    )

    @api.depends("asset_id")
    def _compute_seen_change_id(self):
        for wizard in self:
            wizard.seen_change_id = wizard.asset_id._pan_last_change()

    @api.depends("asset_id")
    def _compute_date(self):
        """Today, or the first day that is not posted"""
        for wizard in self:
            asset = wizard.asset_id
            days = [fields.Date.context_today(wizard)]
            if last := asset._pan_last_posted():
                days.append(last + timedelta(days=1))
            if asset.date_start:
                days.append(asset.date_start)
            wizard.date = max(days)

    @api.depends("asset_id", "date")
    def _compute_book_value(self):
        for wizard in self:
            asset, day = wizard.asset_id, wizard.date
            wizard.book_value = asset._pan_book_value(day) if asset and day else 0.0

    @api.depends("asset_id", "date")
    def _compute_values(self):
        for wizard in self:
            asset = wizard.asset_id
            wizard.value = wizard.book_value
            wizard.salvage_value = asset.salvage_value
            wizard.date_end = asset and asset._pan_stop(asset._pan_rows())

    @api.depends("date", "date_end")
    def _compute_months(self):
        for wizard in self:
            wizard.months = wizard._months()

    def _months(self):
        if not (self.date and self.date_end) or self.date_end < self.date:
            return 0
        clock = type(self.asset_id._pan_clock())()
        after = self.date_end + timedelta(days=1)
        return round(clock.at(after) - clock.at(self.date))

    @api.onchange("months")
    def _onchange_months(self):
        if self.date and self.months > 0 and self.months != self._months():
            self.date_end = self.date + relativedelta(months=self.months, days=-1)

    @api.depends("value", "book_value", "currency_id")
    def _compute_difference(self):
        for wizard in self:
            sign = -1 if wizard.asset_id.purchase_value < 0 else 1
            change = wizard.currency_id.round(wizard.value - wizard.book_value)
            wizard.increase = change if sign * change > 0 else 0.0
            wizard.decrease = -change if sign * change < 0 else 0.0

    @api.depends("increase", "decrease")
    def _compute_account_id(self):
        """The account of the last time"""
        for wizard in self:
            asset, sort = wizard.asset_id, bool(wizard.increase)
            if not (wizard.increase or wizard.decrease):
                wizard.account_id = False
                continue
            last = self.env["pan.asset.change"].search(
                [
                    ("company_id", "=", asset.company_id.id),
                    ("asset_id.profile_id", "=", asset.profile_id.id),
                    ("move_id", "!=", False),
                    ("increase_asset_id", "!=" if sort else "=", False),
                ],
                order="id desc",
                limit=1,
            )
            own = (
                asset.profile_id.account_depreciation_id
                | asset.profile_id.account_asset_id
            )
            wizard.account_id = (last.move_id.line_ids.account_id - own)[:1] or (
                asset.profile_id.account_min_value_id
                if not sort
                else self.env["account.account"]
            )

    def action_modify(self):
        self.ensure_one()
        asset = self.asset_id
        if self.seen_change_id != asset._pan_last_change():
            raise UserError(
                self.env._(
                    "%s was changed in the meantime. Open this window again.",
                    asset.display_name,
                )
            )
        if self.on_hold:
            asset._pan_modify("resume", self.date, self.note)
        elif self.change_type == "pause":
            asset._pan_modify("pause", self.date, self.note, resume=self.date_resume)
        else:
            asset._pan_modify(
                "reevaluate",
                self.date,
                self.note,
                stop=self.date_end,
                value=self.value,
                salvage=self.salvage_value,
                account=self.account_id,
            )
        return {"type": "ir.actions.act_window_close"}
