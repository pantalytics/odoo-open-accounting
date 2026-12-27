# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import fields, models


class ProductTemplate(models.Model):
    _inherit = "product.template"

    pan_digital_service = fields.Boolean(
        string="Digital Service",
        help="Telecommunication, broadcasting and electronic services, such as downloads, "
        "streaming and online software. Sold to consumers in other EU countries they count "
        "for the threshold of 10,000 euros of the One Stop Shop.",
    )
