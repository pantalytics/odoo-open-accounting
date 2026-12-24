# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import Command, api, fields, models

from . import filing


class AccountTax(models.Model):
    _inherit = "account.tax"

    pan_needs_vat = fields.Boolean(compute="_compute_pan_needs_vat")

    @api.depends("type_tax_use", "invoice_repartition_line_ids.tag_ids")
    def _compute_pan_needs_vat(self):
        """The sales of the ICP (3b), and reverse-charged within the Netherlands (1e)"""
        for tax in self:
            tags = tax.invoice_repartition_line_ids.tag_ids
            names = tags.with_context(lang="en_US").mapped("name")
            tax.pan_needs_vat = tax.type_tax_use == "sale" and (
                any(filing.icp_kind(name) for name in names)
                or tax.ubl_cii_tax_category_code == "AE"
                and any(name.startswith("1e") for name in names)
            )

    def _pan_replace(self, taxes):
        """Replace these taxes too, unless another tax does at the same fiscal position:
        a line would get both."""
        self.ensure_one()
        others = self.with_context(active_test=False).search(
            [
                ("id", "!=", self.id),
                ("fiscal_position_ids", "in", self.fiscal_position_ids.ids),
                ("original_tax_ids", "in", taxes.ids),
            ]
        )
        for tax in taxes - self.original_tax_ids - others.original_tax_ids:
            self.original_tax_ids = [Command.link(tax.id)]
        self.fiscal_position_ids.invalidate_recordset(["tax_map"])
