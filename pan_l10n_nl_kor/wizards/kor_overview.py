# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from datetime import timedelta

from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError

from .. import kor


class KorOverview(models.TransientModel):
    _name = "pan.kor.overview"
    _description = "Small Businesses Scheme (KOR)"

    company_id = fields.Many2one(
        "res.company",
        required=True,
        readonly=True,
        default=lambda self: self.env.company.root_id,
    )
    currency_id = fields.Many2one(related="company_id.currency_id")
    year = fields.Integer(
        required=True, default=lambda self: fields.Date.context_today(self).year
    )
    start = fields.Date(compute="_compute_turnover", string="First Day")
    end = fields.Date(compute="_compute_turnover", string="Last Day")
    turnover = fields.Monetary(compute="_compute_turnover")
    last_turnover = fields.Monetary(
        string="Turnover Year Before", compute="_compute_turnover"
    )
    left = fields.Monetary(string="Left", compute="_compute_turnover")
    limit = fields.Monetary(compute="_compute_turnover")
    untaxed = fields.Monetary(string="Without a Tax", compute="_compute_turnover")
    percentage = fields.Float(string="Part of the Limit", compute="_compute_turnover")
    messages = fields.Text(compute="_compute_turnover")

    @api.depends("company_id", "year")
    def _compute_display_name(self):
        for overview in self:
            overview.display_name = f"KOR {overview.year}"

    def _pan_check_company(self):
        """The turnover is counted with SQL, for all branches"""
        if not self.env.su and self.company_id - self.env.user.company_ids:
            raise AccessError(
                self.env._("The overview is for who has access to the main company.")
            )

    @api.depends("company_id", "year")
    def _compute_turnover(self):
        self._pan_check_company()
        today = fields.Date.context_today(self)
        for overview in self:
            company = overview.company_id
            overview.start = company.pan_kor_start
            overview.end = company.pan_kor_end
            year = overview.year if 2020 <= overview.year <= 2100 else today.year
            day = (
                today
                if year == today.year
                else today.replace(year=year, month=12, day=31)
            )
            first, last = company._pan_kor_year(day)
            before = first - relativedelta(years=1)
            overview.limit = kor.LIMIT
            overview.turnover = company._pan_kor_turnover(first, last)
            overview.last_turnover = company._pan_kor_turnover(
                before, first - timedelta(days=1)
            )
            overview.untaxed = -sum(
                company._pan_kor_untaxed(first, last).mapped("balance")
            )
            overview.left = max(kor.LIMIT - overview.turnover, 0)
            overview.percentage = 100 * overview.turnover / kor.LIMIT
            overview.messages = "\n".join(company._pan_kor_messages(day)) or False

    def _pan_year(self):
        self._pan_check_company()
        return self.company_id._pan_kor_year(
            fields.Date.context_today(self).replace(year=self.year, month=12, day=31)
        )

    def action_view_untaxed(self):
        self.ensure_one()
        items = self.company_id._pan_kor_untaxed(*self._pan_year())
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Without a Tax %s", self.year),
            "res_model": "account.move.line",
            "view_mode": "list,form",
            "domain": [("id", "in", items.ids)],
            "context": {"create": False},
        }

    def action_view_items(self):
        self.ensure_one()
        first, last = self._pan_year()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Turnover %s", self.year),
            "res_model": "account.move.line",
            "view_mode": "list,form",
            "domain": [
                ("company_id", "child_of", self.company_id.id),
                ("parent_state", "=", "posted"),
                ("tax_ids.pan_kor_turnover", "=", True),
                ("account_id.account_type", "not in", ("asset_fixed", "income_other")),
                "|",
                "&",
                ("move_id.invoice_date", ">=", first),
                ("move_id.invoice_date", "<=", last),
                "&",
                "&",
                ("move_id.invoice_date", "=", False),
                ("date", ">=", first),
                ("date", "<=", last),
            ],
            "context": {"create": False},
        }
