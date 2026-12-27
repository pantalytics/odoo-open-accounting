# Copyright 2004-2010 Tiny SPRL
# Copyright 2018 ACSONE SA/NV
# Copyright 2020 Coop IT Easy SC
# Copyright 2026 Pantalytics B.V. (port to 19.0)
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import re
from datetime import date

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Command, Domain

TURNOVER_TAGS = ("00", "01", "02", "03", "45")
# Credit notes on the turnover, but also those on exports and other sales of
# grid 47, which do not belong in the listing.
CREDIT_NOTE_TAG = "49"
NOT_LISTED_TAG = "47"
VAT_TAGS = ("54", "64")


class PartnerVATList(models.TransientModel):
    _name = "partner.vat.list"
    _description = "Annual Client Listing"
    _inherit = ["vat.declaration.mixin"]

    year = fields.Char(
        required=True,
        default=lambda _: str(date.today().year - 1),
    )
    limit_amount = fields.Integer(
        string="Turnover Above",
        required=True,
        default=250,
        help="Customers are listed when their turnover of the year, excluding "
        "VAT, is higher than this amount.",
    )
    partner_ids = fields.One2many(
        comodel_name="partner.vat.list.client",
        inverse_name="list_id",
        string="Clients",
        help="You can remove clients/partners which you do "
        "not want to show in xml file",
    )
    missing_vat_partner_ids = fields.Many2many(
        "res.partner", string="Companies without VAT Number", readonly=True
    )
    total_turnover = fields.Monetary(compute="_compute_totals")
    total_vat = fields.Monetary("Total VAT", compute="_compute_totals")

    @api.depends("year")
    def _compute_display_name(self):
        for vat_list in self:
            vat_list.display_name = self.env._(
                "Annual Client Listing %s", vat_list.year
            )

    @api.constrains("year")
    def _check_year(self):
        if any(not re.fullmatch(r"20\d\d", rec.year) for rec in self):
            raise UserError(self.env._("The year is not valid."))

    @api.depends("partner_ids.turnover", "partner_ids.vat_amount")
    def _compute_totals(self):
        for vat_list in self:
            vat_list.total_turnover = sum(vat_list.partner_ids.mapped("turnover"))
            vat_list.total_vat = sum(vat_list.partner_ids.mapped("vat_amount"))

    @api.model
    def _get_turnover_domain(self, items):
        """The items of the turnover: those on a turnover grid, and the credit
        notes unless they are on a sale of grid 47."""
        not_listed = items.env["account.tax.repartition.line"].search(
            [
                ("document_type", "=", "invoice"),
                ("repartition_type", "=", "base"),
                ("tag_ids", "in", self._get_be_tags([NOT_LISTED_TAG]).ids),
            ]
        )
        return Domain("tax_tag_ids", "in", self._get_be_tags(TURNOVER_TAGS).ids) | (
            Domain("tax_tag_ids", "in", self._get_be_tags([CREDIT_NOTE_TAG]).ids)
            & Domain("tax_ids", "not in", not_listed.tax_id.ids)
        )

    @api.model
    def _get_listing_clients(self, company, year):
        """Turnover and VAT of a year for each customer, whatever the amount.

        :return: list of dicts with the keys partners (commercial partners with
            the same VAT number), country, vatnum, turnover and vat_amount
        """
        items, domain = self._get_tagged_items(
            company, date(year, 1, 1), date(year, 12, 31)
        )
        clients = {}
        for key, tag_domain in (
            ("turnover", self._get_turnover_domain(items)),
            (
                "vat_amount",
                Domain("tax_tag_ids", "in", self._get_be_tags(VAT_TAGS).ids),
            ),
        ):
            for partner, balance in items._read_group(
                domain & tag_domain, ["partner_id"], ["balance:sum"]
            ):
                partner = partner.sudo().commercial_partner_id
                country, number = self._split_vat(partner)
                client = clients.setdefault(
                    (country, number) if number else partner.id,
                    {
                        "partners": partner,
                        "country": country,
                        "vatnum": number,
                        "turnover": 0.0,
                        "vat_amount": 0.0,
                    },
                )
                client["partners"] |= partner
                client[key] -= balance
        for client in clients.values():
            client["partners"] = client["partners"].sorted("id")
            for key in ("turnover", "vat_amount"):
                client[key] = company.currency_id.round(client[key])
        return sorted(clients.values(), key=lambda c: (c["vatnum"], c["partners"].ids))

    def get_partners(self):
        self.ensure_one()
        commands = [Command.clear()]
        missing = self.env["res.partner"]
        # Those of which the number itself can be checked
        countries = {*self.env.ref("base.europe").country_ids.mapped("code")}
        countries |= {"EL", "XI", "GB", "CH", "NO"}
        for client in self._get_listing_clients(self.company_id, int(self.year)):
            # Credit notes on last year's invoices can leave a negative amount,
            # which Intervat takes with its sign.
            if abs(client["turnover"]) <= self.limit_amount:
                continue
            partners = client["partners"]
            if not client["vatnum"]:
                # private persons do not belong in the listing
                missing |= partners.filtered(
                    lambda p: p.is_company and p.country_id.code in ("BE", False)
                )
            elif client["country"] in ("BE", "") or (
                # Letters that are no country, on a customer that has none either
                not any(partners.mapped("country_id"))
                and (
                    client["country"] not in countries
                    or not self._is_valid_vat(client["country"], client["vatnum"])
                )
            ):
                is_valid = client["country"] == "BE" and self._is_valid_vat(
                    "BE", client["vatnum"]
                )
                commands.append(
                    Command.create(
                        {
                            "partner_ids": [Command.set(partners.ids)],
                            "name": partners[:1].name,
                            "vat": client["country"] + client["vatnum"],
                            "turnover": client["turnover"],
                            "vat_amount": client["vat_amount"],
                            "issue": not is_valid
                            and self.env._("The VAT number is not valid"),
                        }
                    )
                )

        if len(commands) == 1 and not missing:
            raise UserError(self.env._("No data found for the selected year."))

        self.write(
            {
                "partner_ids": commands,
                "missing_vat_partner_ids": [Command.set(missing.ids)],
            }
        )
        return {
            "name": self.env._("Annual Client Listing"),
            "res_id": self.id,
            "view_mode": "form",
            "res_model": "partner.vat.list",
            "views": [
                (
                    self.env.ref(
                        "l10n_be_vat_reports.partner_vat_list_view_form_clients"
                    ).id,
                    "form",
                )
            ],
            "type": "ir.actions.act_window",
            "target": "current",
        }

    def action_open_missing(self):
        return self._open_customers(self.missing_vat_partner_ids)

    def create_xml(self):
        self.ensure_one()
        self._check_declarant()
        self._check_client_issues(self.partner_ids)
        report = self.env.ref(
            "l10n_be_vat_reports.l10n_be_vat_listing_consignment_xml_report"
        )
        self._check_xml(report, "be_vat_client_listing_consignment.xsd")
        return report.report_action(self, config=False)

    def print_vatlist(self):
        self.ensure_one()

        if not self.partner_ids:
            raise UserError(self.env._("No record to print."))

        return self.env.ref(
            "l10n_be_vat_reports.action_report_l10nvatpartnerlisting"
        ).report_action(self)
