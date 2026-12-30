# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from datetime import timedelta

from odoo import models


class ResCompany(models.Model):
    _inherit = "res.company"

    def compute_fiscalyear_dates(self, current_date):
        """A branch has the fiscal years of its parent company, and whoever may open a
        report may know when the year starts."""
        root = self.root_id.sudo()
        return super(ResCompany, root).compute_fiscalyear_dates(current_date)

    def _pan_fiscal_year(self, day, offset=0):
        """The fiscal year of a day, or the one that many years later. A year can be longer
        or shorter than twelve months, so step from one to the next."""
        dates = self.compute_fiscalyear_dates(day)
        for _step in range(abs(offset)):
            day = (
                dates["date_from"] - timedelta(days=1)
                if offset < 0
                else dates["date_to"] + timedelta(days=1)
            )
            dates = self.compute_fiscalyear_dates(day)
        return dates
