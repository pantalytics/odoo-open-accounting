# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
{
    "name": "Accounting: Pause and Re-evaluate Assets",
    "summary": "Pauses the depreciation of an asset, and changes its life or its value while it runs",
    "version": "19.0.1.1.0",
    "category": "Accounting/Accounting",
    "author": "Pantalytics",
    "website": "https://github.com/pantalytics/odoo-open-accounting",
    "license": "LGPL-3",
    "depends": ["pan_accounting"],
    "data": [
        "security/ir.model.access.csv",
        "security/rules.xml",
        "wizards/pan_asset_modify_views.xml",
        "views/account_asset_views.xml",
    ],
    "installable": True,
}
