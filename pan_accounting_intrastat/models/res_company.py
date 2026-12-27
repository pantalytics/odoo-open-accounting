# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import models


class ResCompany(models.Model):
    _inherit = "res.company"

    def _pan_intrastat_company(self):
        """The company with the VAT number: a branch without its own is part of it"""
        self.ensure_one()
        company = self.sudo()
        while company.parent_id and company.vat in (False, company.parent_id.vat):
            company = company.parent_id
        return company.sudo(self.env.su)

    def _pan_intrastat_companies(self):
        """This company and the branches that declare with it"""
        self.ensure_one()
        family = self.sudo().search([("id", "child_of", self.ids)])
        return family.filtered(
            lambda company: company._pan_intrastat_company() == self
        ).sudo(self.env.su)
