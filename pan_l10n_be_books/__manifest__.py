# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
{
    "name": "Belgian Bookkeeping",
    "summary": "VAT return with checks, closing entry and Intervat file, and the listings",
    "version": "19.0.1.0.0",
    "category": "Accounting/Localizations",
    "author": "Pantalytics",
    "website": "https://github.com/pantalytics/odoo-open-accounting",
    "license": "LGPL-3",
    "depends": [
        "l10n_be",
        "mail",
        # OCA/l10n-belgium 18.0, ported to 19.0 in this repository: the two listings
        "l10n_be_vat_reports",
    ],
    "data": [
        "security/ir.model.access.csv",
        "security/rules.xml",
        "report/vat_return_templates.xml",
        "wizards/vat_confirm_views.xml",
        "views/vat_return_views.xml",
        "views/menus.xml",
        "views/res_config_settings_views.xml",
    ],
    "installable": True,
    "application": False,
}
