# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, fields, models


class AccountTax(models.Model):
    _inherit = "account.tax"

    pan_is_oss = fields.Boolean(compute="_compute_pan_is_oss")
    pan_oss_country_id = fields.Many2one(
        "res.country",
        string="OSS Country",
        compute="_compute_pan_oss_country_id",
        store=True,
        readonly=False,
        help="The member state that gets this VAT on the One Stop Shop return.",
    )

    @api.depends("repartition_line_ids.tag_ids")
    def _compute_pan_is_oss(self):
        tag = self.env.ref("l10n_eu_oss.tag_oss", raise_if_not_found=False)
        for tax in self:
            tax.pan_is_oss = bool(tag) and tag in tax.repartition_line_ids.tag_ids

    @api.depends("fiscal_position_ids.country_id", "repartition_line_ids.tag_ids")
    def _compute_pan_oss_country_id(self):
        """Odoo has the country only on the fiscal position. One that is deleted later must
        not take the country off invoices of last year."""
        for tax in self:
            countries = tax.fiscal_position_ids.country_id
            if not tax.pan_is_oss:
                tax.pan_oss_country_id = False
            elif len(countries) == 1:
                tax.pan_oss_country_id = countries
            else:
                tax.pan_oss_country_id = tax.pan_oss_country_id

    @api.model
    def _pan_oss_taxes(self, companies):
        """Of these companies and their parents, archived ones too"""
        tag = self.env.ref("l10n_eu_oss.tag_oss")
        return (
            self.sudo()
            .with_context(active_test=False)
            .search(
                [
                    ("company_id", "parent_of", companies.ids),
                    ("repartition_line_ids.tag_ids", "in", tag.ids),
                    ("amount_type", "=", "percent"),
                ]
            )
        )
