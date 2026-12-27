# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo.addons.pan_accounting.hooks import keep_bill_terms


def migrate(cr, version):
    keep_bill_terms(cr)
