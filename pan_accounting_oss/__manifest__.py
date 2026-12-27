# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
{
    "name": "Accounting: One Stop Shop",
    "summary": "The quarterly OSS return of the Union scheme, with corrections and its payment",
    "version": "19.0.1.0.0",
    "category": "Accounting/Accounting",
    "author": "Pantalytics",
    "website": "https://github.com/pantalytics/odoo-open-accounting",
    "license": "LGPL-3",
    "depends": [
        "pan_accounting",
        # Odoo Community: the taxes and fiscal positions per country
        "l10n_eu_oss",
        # OCA/reporting-engine
        "report_xlsx",
    ],
    "data": [
        "security/ir.model.access.csv",
        "security/rules.xml",
        "report/pan_oss_return_templates.xml",
        "views/pan_oss_return_views.xml",
        "views/account_tax_views.xml",
        "views/account_move_views.xml",
        "views/product_template_views.xml",
        "views/menus.xml",
    ],
    "installable": True,
}
