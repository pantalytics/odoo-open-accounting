# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, fields, models
from odoo.exceptions import ValidationError


class PanFiscalCategory(models.Model):
    _name = "pan.fiscal.category"
    _description = "Fiscal Category"
    _order = "code, name, id"
    _check_company_auto = True
    _rec_names_search = ["code", "name"]

    code = fields.Char(copy=False)
    name = fields.Char(required=True, translate=True)
    active = fields.Boolean(default=True)
    company_id = fields.Many2one(
        "res.company",
        required=True,
        default=lambda self: self.env.company.root_id,
        domain="[('parent_id', '=', False)]",
        index=True,
    )
    account_ids = fields.Many2many(
        "account.account",
        "pan_fiscal_category_account_rel",
        "category_id",
        "account_id",
        string="Accounts",
        domain="[('internal_group', 'in', ('income', 'expense'))]",
        check_company=True,
    )
    rate_ids = fields.One2many("pan.fiscal.rate", "category_id", copy=True)
    rate = fields.Float(string="Not Deductible", compute="_compute_rate")

    @api.depends("rate_ids.rate", "rate_ids.date_from")
    @api.depends_context("tz")
    def _compute_rate(self):
        today = fields.Date.context_today(self)
        for category in self:
            rates = category.rate_ids.filtered(
                lambda rate: rate.date_from and rate.date_from <= today
            )
            category.rate = rates.sorted("date_from")[-1:].rate

    @api.depends("code", "name")
    def _compute_display_name(self):
        for category in self:
            category.display_name = " ".join(
                filter(None, (category.code, category.name))
            )

    @api.constrains("account_ids", "company_id", "active")
    def _check_accounts(self):
        """An amount counts once"""
        for category in self:
            others = self.search(
                [
                    ("id", "!=", category.id),
                    ("company_id", "=", category.company_id.id),
                    ("account_ids", "in", category.account_ids.ids),
                ]
            )
            if category.active and others:
                raise ValidationError(
                    self.env._(
                        "%(account)s is in %(category)s already.",
                        account=(others.account_ids & category.account_ids)[
                            0
                        ].display_name,
                        category=others[0].display_name,
                    )
                )


class PanFiscalRate(models.Model):
    _name = "pan.fiscal.rate"
    _description = "Fiscal Category Rate"
    _order = "date_from desc"
    _rec_name = "date_from"

    category_id = fields.Many2one(
        "pan.fiscal.category", required=True, index=True, ondelete="cascade"
    )
    date_from = fields.Date(string="From", required=True)
    rate = fields.Float(string="Not Deductible (%)", digits=(16, 4))

    _one_a_day = models.Constraint(
        "UNIQUE(category_id, date_from)", "There is a percentage from this day already."
    )
    _rate = models.Constraint(
        "CHECK(rate >= 0 AND rate <= 100)", "Take a percentage from 0 to 100."
    )
