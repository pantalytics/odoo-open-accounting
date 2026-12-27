# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import fields, models


class ResCompany(models.Model):
    _inherit = "res.company"

    pan_be_vat_periodicity = fields.Selection(
        [("month", "Monthly"), ("quarter", "Quarterly")],
        string="VAT Return Periodicity",
        default="quarter",
    )

    def _pan_be_declarant(self):
        """The company that files for this one: a branch with a VAT number of its own
        files itself, any other branch is on the return of its company."""
        self.ensure_one()
        company = self.sudo()
        while company.parent_id and company.vat in (False, company.parent_id.vat):
            company = company.parent_id
        return company.sudo(False)

    def _pan_files_be_vat(self):
        self.ensure_one()
        return (
            self.sudo().account_fiscal_country_id.code == "BE"
            and self._pan_be_declarant() == self
        )

    def _pan_be_vat_group(self):
        """The companies on the return of this one"""
        self.ensure_one()
        branches = self.sudo().search([("id", "child_of", self.id)])
        return branches.filtered(lambda c: c._pan_be_declarant() == self)


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    pan_be_vat_periodicity = fields.Selection(
        related="company_id.pan_be_vat_periodicity", readonly=False
    )
