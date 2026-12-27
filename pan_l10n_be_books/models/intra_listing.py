# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import fields, models

from . import grids


class PartnerVATIntra(models.TransientModel):
    _inherit = "partner.vat.intra"

    # The listing goes with the return: a quarter for who files per quarter
    period = fields.Selection(default=lambda self: self._default_period()[0])
    year = fields.Integer(default=lambda self: self._default_period()[1])

    def _default_period(self):
        """The last period that is over"""
        periodicity = self.env.company.pan_be_vat_periodicity or "quarter"
        today = fields.Date.context_today(self)
        first = grids.days_of(*grids.period_of(today, periodicity))[0]
        year, period = grids.period_of(fields.Date.subtract(first, days=1), periodicity)
        number = int(period[:-1])
        return (f"3{number}" if period[-1] == "q" else f"{number:02}"), year
