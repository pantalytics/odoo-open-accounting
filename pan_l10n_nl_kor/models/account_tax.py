# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import fields, models


class AccountTax(models.Model):
    _inherit = "account.tax"

    pan_kor_turnover = fields.Boolean(
        string="Counts for the KOR",
        help="Sales with this tax count for the limit of 20,000 euros of the small "
        "businesses scheme. Of the exempt sales only real estate, payments, financial "
        "services and insurance count.",
    )

    def _pan_kor_is_vat(self):
        """Dutch VAT that a customer pays, or that is deducted (5b)"""
        self.ensure_one()
        tax = self.sudo().with_context(lang="en_US")
        lines = tax.invoice_repartition_line_ids.filtered(
            lambda line: line.repartition_type == "tax"
        )
        tags = lines.tag_ids.filtered(lambda tag: tag.country_id.code == "NL")
        if tax.type_tax_use == "sale":
            return tax.amount > 0 and bool(tags)
        return any(tag.name.lstrip("+-").startswith("5b") for tag in tags)
