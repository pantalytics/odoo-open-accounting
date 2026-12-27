# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
{
    "name": "Accounting: Unrealized Currency Gains and Losses",
    "summary": "Values what is open in foreign currencies at the end of a period, with an entry that is reversed the next day",
    "version": "19.0.1.0.0",
    "category": "Accounting/Accounting",
    "author": "Pantalytics",
    "website": "https://github.com/pantalytics/odoo-open-accounting",
    "license": "LGPL-3",
    # report_xlsx: OCA/reporting-engine, comes with pan_accounting already
    "depends": ["pan_accounting", "report_xlsx"],
    "data": [
        "security/ir.model.access.csv",
        "views/account_views.xml",
        "views/res_config_settings_views.xml",
        "report/revaluation_report.xml",
        "wizards/pan_revaluation_views.xml",
    ],
    "assets": {
        "web.assets_backend": [
            "pan_accounting_currency_revaluation/static/src/revaluation_form.js"
        ],
    },
    "installable": True,
}
