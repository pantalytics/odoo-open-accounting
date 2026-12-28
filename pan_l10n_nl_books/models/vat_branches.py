# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""A branch without a VAT number of its own is on the return of the company above it. OCA
leaves it out as long as nobody ticks the fiscal unit, without a word."""

import re

from odoo import Command, api, fields, models
from odoo.fields import Domain

from . import filing

COMPANIES = ["fiscal_unit_company_ids", "pan_branch_ids"]


class ResCompany(models.Model):
    _inherit = "res.company"

    def _pan_btw_number(self):
        self.ensure_one()
        return re.sub(r"[^0-9A-Z]", "", filing.vat_number(self.sudo()).upper())

    def _pan_files_btw(self):
        """In the Netherlands, or from another country with a Dutch VAT number: then these
        books have the Dutch taxes with their rubrieken too"""
        self.ensure_one()
        root = self.sudo().root_id
        if root.account_fiscal_country_id.code == "NL":
            return True
        Position = self.env["account.fiscal.position"].sudo()
        return bool(
            Position.search_count(
                [
                    *Position._check_company_domain(root),
                    ("foreign_vat", "!=", False),
                    ("country_id.code", "=", "NL"),
                ],
                limit=1,
            )
        )

    def _pan_btw_company(self):
        """The company whose VAT number this one reports with: itself, or the nearest one
        above it that has a number of its own"""
        self.ensure_one()
        chain = self.sudo().parent_ids
        found, known = chain[0], {}
        for company in chain:
            if number := company._pan_btw_number():
                found = known.setdefault(number, company)
        return self.browse(found.id)

    def _pan_btw_companies(self, archived=False):
        """What is on the return of this company: itself, and the branches below it that
        report with its VAT number"""
        self.ensure_one()
        below = (
            self.sudo()
            .with_context(active_test=not archived)
            .search([("id", "child_of", self.id), ("id", "!=", self.id)])
        )
        filer = self._pan_btw_company()
        return self | self.browse(
            below.filtered(lambda c: c._pan_btw_company() == filer).ids
        )

    def _pan_no_vat_return(self, date_from, date_to):
        """Whether the tax office asks no return for this period. A hook for a scheme."""
        return False


class VatStatement(models.Model):
    _inherit = "l10n.nl.vat.statement"

    pan_branch_ids = fields.Many2many(
        "res.company",
        "pan_l10n_nl_vat_statement_branch_rel",
        "statement_id",
        "company_id",
        string="Branches without a VAT Number",
        readonly=True,
        copy=False,
    )

    def _pan_set_companies(self):
        """Who is on this return. One that was posted keeps what it had."""
        for statement in self.sudo().filtered(lambda st: st.state == "draft"):
            company = statement.company_id
            if company._pan_btw_company() != company:
                # It is on the return of another company itself
                branches = company.browse()
            else:
                branches = company._pan_btw_companies() - company
            # What was read before has only the companies that are selected
            statement.invalidate_recordset(COMPANIES)
            before = statement.pan_branch_ids
            unit = company.browse(statement._get_company_ids_full_list()) - company
            others = (unit - before) | branches
            if before != branches or others != unit:
                statement.write(
                    {
                        "multicompany_fiscal_unit": bool(others),
                        "fiscal_unit_company_ids": [Command.set(others.ids)],
                        "pan_branch_ids": [Command.set(branches.ids)],
                    }
                )
            statement.invalidate_recordset(COMPANIES)

    @api.model_create_multi
    def create(self, vals_list):
        statements = super().create(vals_list)
        statements._pan_set_companies()
        return statements

    @api.constrains("fiscal_unit_company_ids")
    def _check_fiscal_unit_company_ids(self):
        """A branch reports with the VAT number of the company above it, also when nobody
        filled in its country"""

        def abroad(statement):
            filers = [
                c._pan_btw_company().sudo() for c in statement.fiscal_unit_company_ids
            ]
            return any(
                filer != statement.company_id and filer.country_id.code != "NL"
                for filer in filers
            )

        wrong = self.sudo().filtered(abroad)
        return super(VatStatement, wrong)._check_fiscal_unit_company_ids()

    @api.depends("company_id", "from_date", "to_date")
    def _compute_parent_statement_id(self):
        """OCA cannot choose when there are two of them"""
        for statement in self:
            statement.parent_id = False
            if statement.company_id.sudo().parent_id:
                statement.parent_id = self.sudo().search(
                    [
                        ("multicompany_fiscal_unit", "=", True),
                        ("fiscal_unit_company_ids", "in", statement.company_id.ids),
                        ("company_id", "!=", statement.company_id.id),
                        ("from_date", "=", statement.from_date),
                        ("to_date", "=", statement.to_date),
                    ],
                    order="id",
                    limit=1,
                )

    def _pan_left_out(self):
        """{branch: its items} of this period with a Dutch rubriek that are on no return,
        while the branch is not on this one: posted without it, or an archived branch"""
        self.ensure_one()
        Company = self.env["res.company"]
        on_return = Company.browse(self._get_company_ids_full_list())
        branches = Company.union(
            *[company._pan_btw_companies(archived=True) for company in on_return]
        )
        branches -= on_return
        if not branches or not self.from_date or not self.to_date:
            return {}
        Item = self.env["account.move.line"].sudo()
        items = Item.search(
            self._pan_days(
                Domain("date", ">=", self.from_date)
                & Domain("date", "<=", self.to_date)
            )
            & Domain("company_id", "in", branches.ids)
            & Domain("l10n_nl_vat_statement_id", "=", False)
            & Domain("parent_state", "=", "posted")
            & Domain("tax_tag_ids", "in", list(self._get_tags_map()))
            & Domain(Item._get_tax_exigible_domain())
        )
        return items.grouped("company_id")

    def _pan_check_branches(self):
        messages = []
        filer = self.company_id._pan_btw_company()
        if filer != self.company_id and self.state == "draft":
            messages.append(
                self.env._(
                    "%(branch)s has no VAT number of its own, so it is on the return of "
                    "%(company)s.",
                    branch=self.company_id.name,
                    company=filer.sudo().name,
                )
            )
        for branch, items in self._pan_left_out().items():
            messages.append(
                self.env._(
                    "%(branch)s has no VAT number of its own, and has VAT of this period "
                    "that is on no return: %(moves)s.",
                    branch=branch.name,
                    moves=self._pan_names(items.move_id),
                )
            )
        return messages

    def _pan_changed(self):
        """Also when a branch came, so that nobody posts without it"""
        return super()._pan_changed() or (
            self.state == "draft"
            and bool(self.line_ids)
            and not self.parent_id
            and any(branch.active for branch in self._pan_left_out())
        )
