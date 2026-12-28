# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
{
    "name": "Accounting: Fiscal Categories",
    "summary": "Which costs are deductible, and for how much",
    "version": "19.0.1.0.0",
    "category": "Accounting/Accounting",
    "author": "Pantalytics",
    "website": "https://github.com/pantalytics/odoo-open-accounting",
    "license": "LGPL-3",
    "depends": ["pan_accounting"],
    "data": [
        "security/ir.model.access.csv",
        "security/rules.xml",
        "views/pan_fiscal_category_views.xml",
        "views/pan_fiscal_report_views.xml",
        "views/menus.xml",
    ],
    # Part of Open Accounting: comes with it.
    "auto_install": True,
    "installable": True,
}
