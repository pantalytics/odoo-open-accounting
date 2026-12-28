# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
{
    "name": "Accounting: Tax Closing",
    "summary": "Moves the VAT of a period to one amount to pay or to reclaim, and locks the period",
    "version": "19.0.1.0.0",
    "category": "Accounting/Accounting",
    "author": "Pantalytics",
    "website": "https://github.com/pantalytics/odoo-open-accounting",
    "license": "LGPL-3",
    "depends": ["pan_accounting"],
    "data": [
        "security/ir.model.access.csv",
        "security/rules.xml",
        "views/pan_tax_closing_views.xml",
        "views/account_move_views.xml",
        "views/res_config_settings_views.xml",
    ],
    "installable": True,
}
