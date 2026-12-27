# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""One return for several companies (fiscale eenheid). OCA reads the entries with the
rights and the selected companies of the user. So with one company selected, the others
were left out of the return without a word.

The last file of this module, so that it goes first."""

from odoo import models
from odoo.exceptions import UserError
from odoo.fields import Domain
from odoo.tools import SQL

# Read with other companies selected, they have other entries
PER_COMPANY = ["move_line_ids", "unreported_move_ids"]


class VatStatement(models.Model):
    _inherit = "l10n.nl.vat.statement"

    def _get_company_ids_full_list(self):
        """Straight from the relation: the field hides what is not selected"""
        found = super()._get_company_ids_full_list()
        if self.id and self.multicompany_fiscal_unit:
            self.flush_recordset(["fiscal_unit_company_ids"])
            rel = self._fields["fiscal_unit_company_ids"]
            rows = self.env.execute_query(
                SQL(
                    "SELECT %s FROM %s WHERE %s = %s ORDER BY 1",
                    SQL.identifier(rel.column2),
                    SQL.identifier(rel.relation),
                    SQL.identifier(rel.column1),
                    self.id,
                )
            )
            found += [row[0] for row in rows if row[0] not in found]
        return found

    def _pan_company_domain(self):
        """Whose items are on this return. A hook for who joins or leaves on the way."""
        return Domain("company_id", "in", self._get_company_ids_full_list())

    def _init_move_line_domain(self):
        return super()._init_move_line_domain() & self._pan_company_domain()

    def _pan_last_day(self, company):
        """Until when this return speaks for the company"""
        return self.to_date

    def _pan_vat_number_company(self, company):
        """A branch without a VAT number reports with that of the company above it"""
        on_return = self._get_company_ids_full_list()
        company = company.sudo()
        while not company.vat and company.parent_id.id in on_return:
            company = company.parent_id
        return company.sudo(False)

    def _pan_no_access(self):
        """Names of companies on this return that the user may not see"""
        companies = self.env["res.company"].browse(self._get_company_ids_full_list())
        if self.env.su:
            return ""
        missing = companies - self.env.user.company_ids
        return ", ".join(missing.sudo().mapped("name"))

    def _pan_for_all(self):
        """This return with all its companies selected"""
        self.ensure_one()
        companies = self._get_company_ids_full_list()
        if set(companies) <= set(self.env.companies.ids):
            return self
        if names := self._pan_no_access():
            raise UserError(
                self.env._(
                    "This return is also of %s. Ask somebody who has access to all "
                    "companies on it.",
                    names,
                )
            )
        if self.id:
            self.invalidate_recordset(PER_COMPANY)
        ids = [*self.env.companies.ids, *companies]
        return self.with_context(allowed_company_ids=list(dict.fromkeys(ids)))

    def _pan_checks_for_all(self):
        self.ensure_one()
        if names := self._pan_no_access():
            return [self.env._("This return is also of %s.", names)]
        every = self._pan_for_all()
        messages = every._pan_checks()
        if self.id and every.env != self.env:
            # The screen shows the entries of the companies that are selected
            self.invalidate_recordset(PER_COMPANY)
        return messages

    def statement_update(self):
        return super(VatStatement, self._pan_for_all()).statement_update()

    def post(self):
        return super(VatStatement, self._pan_for_all()).post()

    def reset(self):
        for statement in self:
            super(VatStatement, statement._pan_for_all()).reset()

    def add_all_undeclared_invoices(self):
        return super(VatStatement, self._pan_for_all()).add_all_undeclared_invoices()

    def pan_icp_update(self):
        for statement in self:
            super(VatStatement, statement._pan_for_all()).pan_icp_update()

    def pan_compare_update(self):
        for statement in self:
            super(VatStatement, statement._pan_for_all()).pan_compare_update()
