# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import fields, models


class VatReportWizard(models.TransientModel):
    _inherit = "vat.report.wizard"

    # By tag the report leaves out every tax without one, and counts a base once per tag.
    # By group it adds up to the journal items.
    based_on = fields.Selection(default="taxgroups")
