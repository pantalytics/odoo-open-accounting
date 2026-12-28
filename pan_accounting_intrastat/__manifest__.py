# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
{
    "name": "Accounting: Intrastat",
    "summary": "The monthly Intrastat declaration of goods to and from other EU countries",
    "version": "19.0.1.0.0",
    "category": "Accounting/Accounting",
    "author": "Pantalytics",
    "website": "https://github.com/pantalytics/odoo-open-accounting",
    "license": "LGPL-3",
    "depends": [
        "pan_accounting",
        # OCA/intrastat-extrastat; it needs Sales, Purchase and Inventory
        "intrastat_product",
    ],
    "data": [
        "security/ir.model.access.csv",
        "security/rules.xml",
        "data/pan_intrastat_threshold.xml",
        "report/intrastat_declaration_templates.xml",
        "views/intrastat_product_declaration_views.xml",
        "views/pan_intrastat_threshold_views.xml",
        "views/pan_intrastat_year_views.xml",
        "views/account_move_views.xml",
        "views/product_template_views.xml",
        "views/menus.xml",
    ],
    "post_init_hook": "post_init_hook",
    "installable": True,
}
