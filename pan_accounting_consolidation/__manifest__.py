# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
{
    "name": "Accounting: Consolidation",
    "summary": "Balance sheet and profit and loss of companies with different currencies in one currency",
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
        "report/consolidation_report.xml",
        "wizards/pan_consolidation_views.xml",
    ],
    "installable": True,
}
