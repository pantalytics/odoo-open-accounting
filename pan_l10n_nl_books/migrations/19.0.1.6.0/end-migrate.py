# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """Correct the taxes that are still as Odoo made them. No entry or return changes."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    env["account.chart.template"]._pan_correct_taxes(env["res.company"].search([]))
