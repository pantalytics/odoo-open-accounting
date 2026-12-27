# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
{
    "name": "Dutch Bookkeeping: Small Businesses Scheme (KOR)",
    "summary": "Sales without VAT, VAT as cost, and the turnover against 20,000 euros",
    "version": "19.0.1.0.0",
    "category": "Accounting/Localizations",
    "author": "Pantalytics",
    "website": "https://github.com/pantalytics/odoo-open-accounting",
    "license": "LGPL-3",
    "depends": ["pan_l10n_nl_books"],
    "data": [
        "security/ir.model.access.csv",
        "wizards/kor_overview_views.xml",
        "views/account_move_views.xml",
        "views/account_tax_views.xml",
        "views/res_config_settings_views.xml",
        "views/menus.xml",
    ],
    "post_init_hook": "post_init_hook",
    "installable": True,
}
