# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from datetime import date

from odoo import api, fields, models
from odoo.tools import format_date


class PanIntrastatYear(models.TransientModel):
    """What went over the border this year, next to the thresholds. From the books, so it
    is there for a company that does not have to declare yet."""

    _name = "pan.intrastat.year"
    _description = "Intrastat Running Total"
    _inherit = ["pan.own.source"]

    company_id = fields.Many2one(
        "res.company",
        required=True,
        default=lambda self: self.env.company._pan_intrastat_company(),
    )
    currency_id = fields.Many2one(related="company_id.currency_id")
    year = fields.Integer(
        required=True, default=lambda self: fields.Date.context_today(self).year
    )
    line_ids = fields.One2many(
        "pan.intrastat.year.line", "year_id", compute="_compute_lines", store=True
    )
    threshold_ids = fields.One2many(
        "pan.intrastat.year.threshold", "year_id", compute="_compute_lines", store=True
    )

    @api.depends("company_id", "year")
    def _compute_display_name(self):
        for record in self:
            record.display_name = self.env._("Intrastat %s", record.year)

    @api.depends("company_id", "year")
    def _compute_lines(self):
        for record in self:
            record.line_ids = record.threshold_ids = [fields.Command.clear()]
            if not record.company_id or not 2000 <= record.year <= 2100:
                continue
            totals = {
                flow: record._pan_months(flow) for flow in ("arrivals", "dispatches")
            }
            lines, running = [], dict.fromkeys(totals, 0)
            for month in range(1, 13):
                day = date(record.year, month, 1)
                name = format_date(self.env, day, date_format="MMMM")
                vals = {"month": day, "name": name}
                for flow, months in totals.items():
                    running[flow] += months.get(day, 0)
                    vals[flow] = months.get(day, 0)
                    vals[f"{flow}_total"] = running[flow]
                lines.append(fields.Command.create(vals))
            record.line_ids = lines
            record.threshold_ids = [
                fields.Command.create(record._pan_threshold(flow, months))
                for flow, months in totals.items()
            ]

    def _pan_months(self, flow):
        """{month: value} of this year and the one before"""
        self.ensure_one()
        companies = self.company_id._pan_intrastat_companies()
        moves = self.env["intrastat.product.declaration"]._pan_with_companies(companies)
        values = moves.env["account.move"]._pan_intrastat_values(
            companies, flow, date(self.year - 1, 1, 1), date(self.year, 12, 31)
        )
        return {month: sum(moves.values()) for month, moves in values.items()}

    def _pan_threshold(self, flow, months):
        threshold = self.env["pan.intrastat.threshold"]._pan_find(
            self.company_id.country_id, flow, date(self.year, 12, 31)
        )
        this_year = sum(v for month, v in months.items() if month.year == self.year)
        last_year = sum(v for month, v in months.items() if month.year < self.year)
        limit = threshold.amount
        if not threshold:
            state = "unknown"
        elif not limit:
            state = "letter"
        else:
            state = "above" if max(this_year, last_year) > limit else "below"
        return {
            "declaration_type": flow,
            "this_year": this_year,
            "last_year": last_year,
            "threshold_id": threshold.id,
            "state": state,
        }


class PanIntrastatYearLine(models.TransientModel):
    _name = "pan.intrastat.year.line"
    _description = "Intrastat Running Total Month"
    _order = "month"

    year_id = fields.Many2one("pan.intrastat.year", required=True, ondelete="cascade")
    currency_id = fields.Many2one(related="year_id.currency_id")
    month = fields.Date(string="First Day")
    name = fields.Char(string="Month")
    arrivals = fields.Monetary()
    arrivals_total = fields.Monetary(string="Arrivals This Year")
    dispatches = fields.Monetary()
    dispatches_total = fields.Monetary(string="Dispatches This Year")


class PanIntrastatYearThreshold(models.TransientModel):
    _name = "pan.intrastat.year.threshold"
    _description = "Intrastat Running Total Threshold"

    year_id = fields.Many2one("pan.intrastat.year", required=True, ondelete="cascade")
    currency_id = fields.Many2one(related="year_id.currency_id")
    declaration_type = fields.Selection(
        [("arrivals", "Arrivals"), ("dispatches", "Dispatches")], string="Type"
    )
    this_year = fields.Monetary()
    last_year = fields.Monetary()
    threshold_id = fields.Many2one("pan.intrastat.threshold", string="From the List")
    amount = fields.Monetary(related="threshold_id.amount", string="Threshold")
    date_from = fields.Date(related="threshold_id.date_from")
    source = fields.Char(related="threshold_id.source")
    state = fields.Selection(
        [
            ("below", "Below"),
            ("above", "Above"),
            ("letter", "By Letter"),
            ("unknown", "Not Filled In"),
        ],
        string="Status",
    )
