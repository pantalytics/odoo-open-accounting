# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, fields, models


class PanIntrastatThreshold(models.Model):
    _name = "pan.intrastat.threshold"
    _description = "Intrastat Threshold"
    _order = "country_id, declaration_type, date_from desc"
    _rec_name = "country_id"

    country_id = fields.Many2one("res.country", required=True, ondelete="cascade")
    currency_id = fields.Many2one(related="country_id.currency_id")
    declaration_type = fields.Selection(
        [("arrivals", "Arrivals"), ("dispatches", "Dispatches")],
        string="Type",
        required=True,
    )
    date_from = fields.Date(string="Valid From", required=True)
    amount = fields.Monetary(
        help="Per calendar year. Zero: this country has no amount, its statistics office "
        "tells who has to declare."
    )
    source = fields.Char(required=True)

    _once = models.UniqueIndex(
        "(country_id, declaration_type, date_from)",
        "There is a threshold from this date already.",
    )

    @api.model
    def _pan_find(self, country, declaration_type, day):
        return self.search(
            [
                ("country_id", "=", country.id),
                ("declaration_type", "=", declaration_type),
                ("date_from", "<=", day),
            ],
            order="date_from desc",
            limit=1,
        )
