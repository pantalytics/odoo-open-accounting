# Copyright 2004-2010 Tiny SPRL
# Copyright 2018 ACSONE SA/NV
# Copyright 2020 Coop IT Easy SC
# Copyright 2026 Pantalytics B.V. (port to 19.0)
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).
import re
from datetime import date

from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Command, Domain

TAX_TAGS_DICT = {
    "44": "S",
    "46L": "L",
    "46T": "T",
    "48s44": "S",
    "48s46L": "L",
    "48s46T": "T",
}
# The United Kingdom left the VAT territory of the EU on this day; Northern
# Ireland (XI) stayed in it for goods.
BREXIT = date(2021, 1, 1)


class PartnerVATIntra(models.TransientModel):
    """
    Partner Vat Intra Wizard
    """

    _name = "partner.vat.intra"
    _description = "Intra-Community Listing"
    _inherit = ["vat.declaration.mixin"]

    period = fields.Selection(
        [
            ("01", "January"),
            ("02", "February"),
            ("03", "March"),
            ("04", "April"),
            ("05", "May"),
            ("06", "June"),
            ("07", "July"),
            ("08", "August"),
            ("09", "September"),
            ("10", "October"),
            ("11", "November"),
            ("12", "December"),
            ("31", "1st Quarter"),
            ("32", "2nd Quarter"),
            ("33", "3rd Quarter"),
            ("34", "4th Quarter"),
            ("00", "Full Year"),
        ],
        required=True,
        default=lambda self: f"{self._get_last_month().month:02}",
    )
    year = fields.Integer(
        required=True, default=lambda self: self._get_last_month().year
    )
    period_code = fields.Char(
        compute="_compute_period",
        inverse="_inverse_period_code",
        help="ppyyyy, where pp is a month ('01' to '12'), a quarter ('31' to "
        "'34') or a full year ('00').",
    )
    month = fields.Integer(compute="_compute_period")
    quarter = fields.Integer(compute="_compute_period")
    date_start = fields.Date("Start date", compute="_compute_period")
    date_end = fields.Date("End date", compute="_compute_period")
    client_ids = fields.One2many(
        comodel_name="vat.intra.client",
        inverse_name="intra_id",
        string="Clients",
        help="You can remove clients/partners which you do "
        "not want to show in xml file",
    )
    partner_wo_vat = fields.Integer(
        string="Partner without VAT", compute="_compute_sums"
    )
    amount_total = fields.Monetary(string="Total", compute="_compute_sums")
    vat_return_amount = fields.Monetary(
        string="VAT Return (44 + 46 - 48)", compute="_compute_vat_return_amount"
    )
    difference = fields.Monetary(compute="_compute_vat_return_amount")

    @api.model
    def _get_last_month(self):
        return fields.Date.context_today(self) - relativedelta(months=1)

    @api.depends("period", "year")
    def _compute_period(self):
        for vat_intra in self:
            period, year = vat_intra.period or "00", vat_intra.year
            is_quarter = period.startswith("3")
            vat_intra.quarter = int(period[1]) if is_quarter else False
            vat_intra.month = False if is_quarter else int(period)
            vat_intra.period_code = f"{period}{year:04}"
            if not 2000 <= year <= 2100:
                vat_intra.date_start = vat_intra.date_end = False
                continue
            if vat_intra.quarter:
                start, months = date(year, vat_intra.quarter * 3 - 2, 1), 3
            elif vat_intra.month:
                start, months = date(year, vat_intra.month, 1), 1
            else:
                start, months = date(year, 1, 1), 12
            vat_intra.date_start = start
            vat_intra.date_end = start + relativedelta(months=months, days=-1)

    @api.depends("period", "year")
    def _compute_display_name(self):
        periods = dict(self._fields["period"]._description_selection(self.env))
        for vat_intra in self:
            vat_intra.display_name = self.env._(
                "Intra-Community Listing %(period)s %(year)s",
                period=periods.get(vat_intra.period) or "",
                year=vat_intra.year,
            )

    def _get_file_period(self):
        """2026-Q3, 2026-11 or 2026"""
        period = self.period
        if period == "00":
            return str(self.year)
        return f"{self.year}-" + (f"Q{period[1]}" if period[0] == "3" else period)

    def _inverse_period_code(self):
        for vat_intra in self:
            code = vat_intra.period_code or ""
            if not re.fullmatch(r"(0\d|1[0-2]|3[1-4])\d{4}", code):
                raise UserError(self.env._("Period code is not valid."))
            vat_intra.write({"period": code[:2], "year": int(code[2:])})

    @api.constrains("year")
    def _check_year(self):
        if any(not 2000 <= rec.year <= 2100 for rec in self):
            raise UserError(self.env._("The year is not valid."))

    @api.depends("client_ids.amount", "client_ids.vatnum")
    def _compute_sums(self):
        for vat_intra in self:
            clients = vat_intra.client_ids
            vat_intra.partner_wo_vat = len(clients.filtered(lambda c: not c.vatnum))
            vat_intra.amount_total = sum(clients.mapped("amount"))

    @api.depends("company_id", "date_start", "date_end", "amount_total")
    def _compute_vat_return_amount(self):
        for vat_intra in self:
            vat_intra.vat_return_amount = (
                self._get_vat_return_amounts(
                    vat_intra.company_id, vat_intra.date_start, vat_intra.date_end
                )["total"]
                if vat_intra.date_start
                else 0.0
            )
            vat_intra.difference = vat_intra.vat_return_amount - vat_intra.amount_total

    # Figures

    @api.model
    def _get_vat_return_amounts(self, company, date_from, date_to):
        """Grids 44, 46 and 48 of the VAT return, and 44 + 46 - 48 in total.

        :return: dict with the keys "44", "46", "48" and "total"
        """
        amounts = {"44": 0.0, "46": 0.0, "48": 0.0}
        tags = self._get_be_tags(TAX_TAGS_DICT)
        items, domain = self._get_tagged_items(company, date_from, date_to)
        for tag, balance in items._read_group(
            domain & Domain("tax_tag_ids", "in", tags.ids),
            ["tax_tag_ids"],
            ["balance:sum"],
        ):
            if tag in tags:
                grid = tag.with_context(lang="en_US").name[:2]
                amounts[grid] += balance if grid == "48" else -balance
        amounts = {
            grid: company.currency_id.round(amount) for grid, amount in amounts.items()
        }
        amounts["total"] = company.currency_id.round(
            amounts["44"] + amounts["46"] - amounts["48"]
        )
        return amounts

    @api.model
    def _get_client_issue(self, code, country, number, date_from):
        """Why Intervat would not take this customer, or False."""
        if not number:
            return self.env._("No VAT number")
        if country == "BE":
            return self.env._("Belgian VAT number")
        if country == "XI" and date_from >= BREXIT:
            if code == "S":
                return self.env._("Northern Ireland is in the EU for goods only")
        elif country == "GB" and date_from < BREXIT:
            pass
        else:
            member_states = {
                "EL" if state == "GR" else state
                for state in self.env.ref("base.europe").country_ids.mapped("code")
            }
            if country not in member_states:
                return self.env._("Not a VAT number of an EU member state")
        if not self._is_valid_vat(country, number):
            return self.env._("The VAT number is not valid")
        return False

    @api.model
    def _get_intra_clients(self, company, date_from, date_to):
        """The listing of a period, one dict for each VAT number and code.

        :return: list of dicts with the keys

            * partner_ids: ids of the customers (commercial partners)
            * partner_name: name of the first of them
            * country, vatnum, vat: "EL", "094259216", "EL094259216"
            * code: L (goods), S (services) or T (triangular)
            * amount: invoices less credit notes, in company currency
            * issue: why Intervat would not take this customer, or False
        """
        tags = self._get_be_tags(TAX_TAGS_DICT)
        items, domain = self._get_tagged_items(company, date_from, date_to)
        partners, amounts = {}, {}
        for partner, tag, balance in items._read_group(
            domain & Domain("tax_tag_ids", "in", tags.ids),
            ["partner_id", "tax_tag_ids"],
            ["balance:sum"],
        ):
            if tag not in tags:
                continue
            partner = partner.sudo().commercial_partner_id
            code = TAX_TAGS_DICT[tag.with_context(lang="en_US").name]
            country, number = self._split_vat(partner)
            # without a number, the customers stay apart
            key = (country, number, code, 0 if number else partner.id)
            partners[key] = partners.get(key, partner) | partner
            amounts[key] = amounts.get(key, 0.0) - balance
        clients = []
        for key in sorted(amounts):
            country, number, code, _partner_id = key
            amount = company.currency_id.round(amounts[key])
            if company.currency_id.is_zero(amount):
                continue
            customers = partners[key].sorted("id")
            clients.append(
                {
                    "partner_ids": customers.ids,
                    "partner_name": customers[:1].name or self.env._("No customer"),
                    "country": country,
                    "vatnum": number,
                    "vat": country + number,
                    "code": code,
                    "amount": amount,
                    "issue": self._get_client_issue(code, country, number, date_from),
                }
            )
        return clients

    @api.model
    def _get_period_code(self, date_from, date_to):
        """The period code of a month, a quarter or a year."""
        for code in [f"{month:02}" for month in range(13)] + ["31", "32", "33", "34"]:
            period = self.new({"period": code, "year": date_from.year})
            if (period.date_start, period.date_end) == (date_from, date_to):
                return period.period_code
        raise UserError(
            self.env._("The listing is made for a month, a quarter or a year.")
        )

    @api.model
    def action_open_period(self, company, date_from, date_to):
        """Make the listing of a company for a period and open it."""
        return (
            self.with_company(company)
            .create(
                {
                    "company_id": company.id,
                    "period_code": self._get_period_code(date_from, date_to),
                }
            )
            .get_partners()
        )

    # Buttons

    def get_partners(self):
        self.ensure_one()
        self.client_ids = [Command.clear()] + [
            Command.create(
                {**client, "partner_ids": [Command.set(client["partner_ids"])]}
            )
            for client in self._get_intra_clients(
                self.company_id, self.date_start, self.date_end
            )
        ]
        return {
            "name": self.env._("Intra-Community Listing"),
            "res_id": self.id,
            "view_mode": "form",
            "res_model": "partner.vat.intra",
            "views": [(self.env.ref("l10n_be_vat_reports.view_vat_intra").id, "form")],
            "type": "ir.actions.act_window",
            "target": "current",
        }

    def create_xml(self):
        self.ensure_one()
        if not self.client_ids:
            raise UserError(self.env._("No record to print."))
        self._check_declarant()
        self._check_client_issues(self.client_ids)
        report = self.env.ref(
            "l10n_be_vat_reports.l10n_be_vat_intra_consignment_xml_report"
        )
        self._check_xml(report, "be_vat_intra_consignment.xsd")
        return report.report_action(self, config=False)

    def print_vat_intra(self):
        self.ensure_one()

        if not self.client_ids:
            raise UserError(self.env._("No record to print."))

        return self.env.ref(
            "l10n_be_vat_reports.action_report_l10nvatintraprint"
        ).report_action(self)
