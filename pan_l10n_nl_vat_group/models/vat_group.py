# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""Who is in the VAT group, and from when to when.

Belastingdienst, "Gevolgen fiscale eenheid voor de btw" (read 27 December 2026): one
return for all parts, with the number of the group; no VAT on what the parts sell each
other ("De onderdelen van de fiscale eenheid mogen elkaar hiervoor geen btw in rekening
brengen"); and each part gives its own VAT number to a business abroad.
https://www.belastingdienst.nl/wps/wcm/connect/bldcontentnl/belastingdienst/zakelijk/btw/hoe_werkt_de_btw/voor_wie_geldt_de_btw/fiscale_eenheid/gevolgen_fiscale_eenheid_voor_de_btw
"""

import re
from datetime import date

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError


class VatGroup(models.Model):
    _name = "pan.l10n.nl.vat.group"
    _description = "VAT Group"
    _order = "name, id"

    name = fields.Char(required=True)
    active = fields.Boolean(default=True)
    vat = fields.Char(
        string="VAT Return Number",
        help="The number the group files its return with. Each company keeps its own VAT "
        "number, for customers abroad and the ICP declaration.",
    )
    company_id = fields.Many2one(
        "res.company",
        string="Main Company",
        required=True,
        default=lambda self: self.env.company,
        help="Has the return of the group, and pays it.",
    )
    member_ids = fields.One2many(
        "pan.l10n.nl.vat.group.member", "group_id", string="Members", copy=False
    )

    @api.constrains("vat")
    def _check_vat(self):
        """Nine digits, B and two digits, with or without NL and dots"""
        for group in self.filtered("vat"):
            number = re.sub(r"[^0-9A-Z]", "", group.vat.upper()).removeprefix("NL")
            if not re.fullmatch(r"\d{9}B\d{2}", number):
                raise ValidationError(
                    self.env._("A VAT return number looks like 123456789B01.")
                )

    @api.constrains("company_id", "active")
    def _check_company(self):
        for group in self.sudo().filtered("active"):
            for other, _start, _end in self._pan_group_of(group.company_id):
                if other != group:
                    raise ValidationError(
                        self.env._(
                            "%(company)s is in a VAT group already: %(group)s.",
                            company=group.company_id.name,
                            group=other.name,
                        )
                    )
        self.member_ids._check_company()

    def _pan_check_own(self, companies=()):
        """Who is in a group has no return of its own any more, so that is only for who
        has access to all companies in it"""
        if self.env.su:
            return
        group = self.sudo()
        found = {*companies, *(group.company_id | group.member_ids.company_id).ids}
        if found - {False, None, *self.env.user.company_ids.ids}:
            raise AccessError(
                self.env._("You have no access to all companies of this VAT group.")
            )

    @api.model_create_multi
    def create(self, vals_list):
        self.browse()._pan_check_own({vals.get("company_id") for vals in vals_list})
        groups = super().create(vals_list)
        groups._pan_check_own()
        for group in groups:
            group.company_id._pan_make_vat_group_position()
        return groups

    def write(self, vals):
        self._pan_check_own({vals.get("company_id")})
        posted = "company_id" in vals and self._pan_posted()
        if posted:
            raise UserError(
                self.env._(
                    "%s is posted. Reset it to draft first.", next(iter(posted)).name
                )
            )
        res = super().write(vals)
        self._pan_check_own()
        if "company_id" in vals:
            self.company_id._pan_make_vat_group_position()
        return res

    @api.ondelete(at_uninstall=False)
    def _unlink_except_no_access(self):
        self._pan_check_own()

    # Who -------------------------------------------------------------------------------

    @api.model
    def _pan_companies_under(self, company):
        """With the branches that have no VAT number of their own"""
        return company._pan_btw_companies().sudo()

    def _pan_periods(self, first=date.min, last=date.max):
        """[(companies, from, to)] of the members within these days. The main company is
        always in."""
        self.ensure_one()
        group = self.sudo()
        found = [(self._pan_companies_under(group.company_id), first, last)]
        for member in group.member_ids:
            start = max(member.date_from, first)
            end = min(member.date_to or date.max, last)
            if start <= end:
                companies = self._pan_companies_under(member.company_id)
                found.append((companies, start, end))
        return found

    @api.model
    def _pan_group_of(self, company):
        """[(group, from, to)] of a company, also when it is the main one"""
        groups = self.sudo().search([])
        return [
            (group, start, end)
            for group in groups
            for companies, start, end in group._pan_periods()
            if company.id in companies.ids
        ]

    def _pan_on(self, day):
        """The companies in the group on this day"""
        return self.env["res.company"].union(
            *[
                companies.sudo(False)
                for companies, start, end in self._pan_periods()
                if start <= day <= end
            ]
        )

    @api.model
    def _pan_between_members(self, company, partner, day):
        """Whether a sale of this company to this contact stays within its group"""
        partner = partner.sudo().commercial_partner_id
        for group, start, end in self._pan_group_of(company):
            if start <= day <= end:
                others = group._pan_on(day) - company
                if partner in others.sudo().partner_id.commercial_partner_id:
                    return True
        return False

    # Returns that are posted ----------------------------------------------------------

    def _pan_posted(self):
        """{return: who is on it, and when}"""
        statements = (
            self.env["l10n.nl.vat.statement"]
            .sudo()
            .search([("pan_vat_group_id", "in", self.ids), ("state", "!=", "draft")])
        )
        return {
            statement: sorted(
                (companies.ids, start, end)
                for companies, start, end in statement.pan_vat_group_id._pan_periods(
                    statement.from_date, statement.to_date
                )
            )
            for statement in statements
        }

    def _pan_check_posted(self, before):
        """Who joins or leaves may not change a return that was filed"""
        for statement, members in self._pan_posted().items():
            if before.get(statement) != members:
                raise UserError(
                    self.env._("%s is posted. Reset it to draft first.", statement.name)
                )


class VatGroupMember(models.Model):
    _name = "pan.l10n.nl.vat.group.member"
    _description = "VAT Group Member"
    _order = "date_from, id"

    group_id = fields.Many2one(
        "pan.l10n.nl.vat.group", required=True, ondelete="cascade", index=True
    )
    company_id = fields.Many2one("res.company", required=True)
    vat = fields.Char(string="VAT Number", compute="_compute_vat")
    date_from = fields.Date(string="Joined On", required=True)
    date_to = fields.Date(string="Last Day")

    _dates = models.Constraint(
        "CHECK(date_to IS NULL OR date_to >= date_from)",
        "The last day is before the first day.",
    )

    @api.depends("company_id.vat")
    @api.depends_context("uid")
    def _compute_vat(self):
        own = self.env.user.company_ids
        for member in self:
            company = member.company_id
            member.vat = (self.env.su or company in own) and company.vat

    @api.constrains("company_id", "date_from", "date_to", "group_id")
    def _check_company(self):
        nl = self.env.ref("base.nl")
        for member in self.sudo():
            company, main = member.company_id, member.group_id.company_id
            if company.account_fiscal_country_id != nl:
                raise ValidationError(
                    self.env._("%s is not in the Netherlands.", company.name)
                )
            if company.currency_id != main.currency_id:
                raise ValidationError(
                    self.env._("%s has another currency.", company.name)
                )
            end = member.date_to or date.max
            Group = self.env["pan.l10n.nl.vat.group"]
            spells = [
                spell
                for spell in Group._pan_group_of(company)
                if spell[1] <= end and spell[2] >= member.date_from
            ]
            if len(spells) > 1:
                raise ValidationError(
                    self.env._(
                        "%s is in a VAT group already in these days.", company.name
                    )
                )

    @api.model_create_multi
    def create(self, vals_list):
        groups = self.group_id.browse({vals.get("group_id") for vals in vals_list})
        groups = groups.exists()
        groups._pan_check_own({vals.get("company_id") for vals in vals_list})
        before = groups._pan_posted()
        members = super().create(vals_list)
        members.group_id._pan_check_own()
        members.group_id._pan_check_posted(before)
        for member in members:
            member.company_id._pan_make_vat_group_position()
        return members

    def write(self, vals):
        groups = self.group_id | self.group_id.browse(vals.get("group_id"))
        groups._pan_check_own({vals.get("company_id")})
        before = groups._pan_posted()
        res = super().write(vals)
        groups._pan_check_posted(before)
        if "company_id" in vals:
            for member in self:
                member.company_id._pan_make_vat_group_position()
        return res

    def unlink(self):
        groups = self.group_id
        groups._pan_check_own()
        before = groups._pan_posted()
        res = super().unlink()
        groups._pan_check_posted(before)
        return res
