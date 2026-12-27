# Copyright 2022 Coop IT Easy SC
# Copyright 2026 Pantalytics B.V. (port to 19.0)
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl.html).

import logging
import re
from pathlib import Path

from lxml import etree

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Domain

_logger = logging.getLogger(__name__)

SCHEMA_DIR = Path(__file__).parent.parent / "reports"
# Imported by both schemas in reports/, but not distributed with this module.
IMPORTED_SCHEMAS = ("IntervatInputCommon_v0_9.xsd", "IntervatIsoTypes_v0_9.xsd")


class VATDeclarationMixin(models.AbstractModel):
    _name = "vat.declaration.mixin"
    _description = "VAT Declaration Mixin"

    company_id = fields.Many2one(
        "res.company",
        required=True,
        readonly=True,
        default=lambda self: self.env.company,
    )
    currency_id = fields.Many2one(related="company_id.currency_id")
    declarant_partner_id = fields.Many2one(
        "res.partner", "Declarant partner", compute="_compute_declarant_partner_id"
    )
    declarant_vat = fields.Char(
        string="Declarant Tax ID",
        compute="_compute_declarant_vat",
    )
    declarant_phone = fields.Char(
        compute="_compute_declarant_phone",
    )
    declarant_reference = fields.Char(
        compute="_compute_declarant_reference", store=True
    )
    comments = fields.Text()

    @api.depends("company_id")
    def _compute_declarant_partner_id(self):
        for declaration in self:
            partner = declaration.company_id.partner_id
            invoice_id = partner.address_get(["invoice"]).get("invoice")
            declaration.declarant_partner_id = invoice_id or partner

    @api.depends("company_id")
    def _compute_declarant_vat(self):
        for rec in self:
            rec.declarant_vat = self._get_company_be_vat(rec.company_id)

    @api.depends("declarant_partner_id")
    def _compute_declarant_phone(self):
        for rec in self:
            phone = rec.declarant_partner_id.phone
            if phone:
                starts_with_plus = phone.strip().startswith("+")
                # remove any non-digit character
                phone = re.sub(r"\D", "", phone)
                if starts_with_plus:
                    phone = "+" + phone
            if not phone:
                phone = False
            rec.declarant_phone = phone

    @api.depends("company_id")
    def _compute_declarant_reference(self):
        for rec in self:
            sequence = self.env["ir.sequence"].next_by_code("declarantnum") or ""
            rec.declarant_reference = (rec.declarant_vat or "") + sequence[-4:]

    # VAT numbers

    @api.model
    def _split_vat(self, partner):
        """The member state and the number of a partner's VAT number, as the
        Intervat files want them: ("NL", "123456782B90"), ("", "") if none.

        Greece is EL and never GR. A number without a member state takes the
        partner's country, or is Belgian when there is none and it can be.
        """
        partner = partner.sudo().commercial_partner_id
        vat = re.sub(r"[^A-Z0-9+*]", "", (partner.vat or "").upper())
        # Before the number on many a letterhead
        vat = re.sub(r"^(BTW|TVA|MWST|VAT|KBO|BCE)(NR|NO|N)?(?=(BE)?\d)", "", vat)
        if not vat:
            return "", ""
        country, number = vat[:2], vat[2:]
        if not country.isalpha():
            country, number = partner.country_id.code or "", vat
            if not country and self._is_valid_vat("BE", vat.zfill(10)):
                country = "BE"
        if country == "GR":
            country = "EL"
        if country == "BE" and len(number) == 9:
            number = f"0{number}"
        return country, number

    @api.model
    def _is_valid_vat(self, country, number):
        country = {"EL": "GR", "XI": "GB"}.get(country, country)
        if country == "BE" and not re.fullmatch(r"[01]\d{9}", number):
            return False
        return bool(
            number and self.env["res.partner"]._check_vat_number(country, number)
        )

    @api.model
    def _get_company_be_vat(self, company):
        """The Belgian VAT number of a company, without BE: its own number, or
        that of its VAT registration in Belgium if it is a foreign company."""
        country, number = self._split_vat(company.partner_id)
        if country == "BE":
            return number
        registration = self.env["account.fiscal.position"].search(
            [
                *self.env["account.fiscal.position"]._check_company_domain(company),
                ("country_id.code", "=", "BE"),
                ("foreign_vat", "!=", False),
            ],
            limit=1,
        )
        number = re.sub(r"\D", "", registration.foreign_vat or "")
        return number.zfill(10) if number else False

    # Journal items

    @api.model
    def _get_vat_unit(self, company):
        """The company and its branches that file one VAT return together."""

        def vat(company):
            return "".join(self._split_vat(company.partner_id))

        company = company.sudo()
        while company.parent_id and vat(company) in ("", vat(company.parent_id)):
            company = company.parent_id
        number = vat(company)
        unit = to_do = company
        while to_do:
            to_do = to_do.child_ids.filtered(lambda c: vat(c) in ("", number))
            unit |= to_do
        return unit

    @api.model
    def _get_tagged_items(self, company, date_from, date_to):
        """The journal item model that sees the whole VAT unit of the company,
        and the domain of its posted items in the period."""
        unit = self._get_vat_unit(company)
        hidden = unit - self.env.user.company_ids
        if hidden and not self.env.su:
            raise UserError(
                self.env._(
                    "You need access to %(companies)s: they share the VAT number of %(company)s.",
                    companies=", ".join(hidden.mapped("name")),
                    company=company.name,
                )
            )
        items = self.env["account.move.line"].with_context(allowed_company_ids=unit.ids)
        domain = Domain(
            [
                ("company_id", "in", unit.ids),
                ("parent_state", "=", "posted"),
                ("date", ">=", date_from),
                ("date", "<=", date_to),
            ]
        )
        return items, domain

    @api.model
    def _get_be_tags(self, names):
        be_id = self.env.ref("base.be").id
        tags = self.env["account.account.tag"]
        for name in names:
            tags |= tags._get_tax_tags(name, be_id)
        return tags

    # File

    def _check_declarant(self):
        self.ensure_one()
        if not self.declarant_vat:
            raise UserError(
                self.env._("%s has no Belgian VAT number.", self.company_id.name)
            )
        if self.currency_id != self.env.ref("base.EUR"):
            raise UserError(
                self.env._("The books of %s are not in euro.", self.company_id.name)
            )
        partner = self.declarant_partner_id
        missing = [
            partner._fields[name]._description_string(self.env)
            for name in ("street", "zip", "city", "country_id", "email", "phone")
            if not partner[name]
        ]
        if missing:
            raise UserError(
                self.env._(
                    "Fill in on the address of %(company)s: %(fields)s.",
                    company=self.company_id.name,
                    fields=", ".join(missing),
                )
            )

    def action_refresh(self):
        """The list again, on the same page"""
        self.get_partners()

    @api.model
    def _open_customers(self, partners):
        action = {
            "type": "ir.actions.act_window",
            "name": self.env._("Customers"),
            "res_model": "res.partner",
            "domain": [("id", "in", partners.ids)],
            "view_mode": "list,form",
            "context": {"active_test": False},
        }
        if len(partners) == 1:
            action.update(res_id=partners.id, view_mode="form")
        return action

    def _check_client_issues(self, clients):
        issues = clients.filtered("issue")
        if issues:
            raise UserError(
                self.env._(
                    "Correct these customers and press Refresh, or remove them from the "
                    "list:\n%s",
                    "\n".join(f"{c.display_name}: {c.issue}" for c in issues),
                )
            )

    @api.model
    def _get_xml_schema(self, name, extra_dir=None):
        """The schema ``name`` of reports/, or None as long as one of the
        schemas that it imports is not there. ``extra_dir`` is searched for
        the imported schemas that reports/ lacks."""
        paths = {}
        for imported in IMPORTED_SCHEMAS:
            for folder in filter(None, (SCHEMA_DIR, extra_dir)):
                if (Path(folder) / imported).is_file():
                    paths[imported] = str(Path(folder) / imported)
                    break
            else:
                return None

        parser = etree.XMLParser(no_network=True, resolve_entities=False)
        document = etree.parse(str(SCHEMA_DIR / name), parser)
        for node in document.iter("{http://www.w3.org/2001/XMLSchema}import"):
            node.set("schemaLocation", paths[node.get("schemaLocation")])
        return etree.XMLSchema(document)

    def _check_xml(self, report, schema_name):
        """Validate the file against the schema, if it is complete."""
        self.ensure_one()
        schema = self._get_xml_schema(schema_name)
        if schema is None:
            _logger.info(
                "%s is not validated: put %s in %s",
                schema_name,
                " and ".join(IMPORTED_SCHEMAS),
                SCHEMA_DIR,
            )
            return
        content = report._render(report, self.ids, {})[0]
        if not schema.validate(etree.fromstring(content)):
            raise UserError(
                self.env._(
                    "Intervat would refuse this file:\n%s",
                    "\n".join(error.message for error in schema.error_log),
                )
            )
