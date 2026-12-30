# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, fields, models


class MisReportInstancePeriod(models.Model):
    _inherit = "mis.report.instance.period"

    # MIS Builder's own "Year" is always January to December.
    type = fields.Selection(
        selection_add=[("fiscal_year", "Fiscal Year"), ("date_range",)]
    )

    @api.depends("report_instance_id.query_company_ids")
    def _compute_dates(self):
        fiscal = self.filtered(
            lambda p: (
                p.type == "fiscal_year"
                and p.mode == "relative"
                and p.report_instance_id.comparison_mode
            )
        )
        super(MisReportInstancePeriod, self - fiscal)._compute_dates()
        for period in fiscal:
            report = period.report_instance_id
            company = report.query_company_ids[:1] or self.env.company
            first = company._pan_fiscal_year(report.pivot_date, period.offset)
            last = company._pan_fiscal_year(
                first["date_from"], max(period.duration, 1) - 1
            )
            period.date_from, period.date_to = first["date_from"], last["date_to"]
            period.valid = True
