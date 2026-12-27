# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
{
    "name": "Accounting: Year End",
    "summary": "Closing a period with its checks, the returns that are due, and the year-end file",
    "version": "19.0.1.0.0",
    "category": "Accounting/Accounting",
    "author": "Pantalytics",
    "website": "https://github.com/pantalytics/odoo-open-accounting",
    "license": "LGPL-3",
    "depends": [
        "pan_accounting",
        # OCA/reporting-engine
        "report_xlsx",
    ],
    "data": [
        "security/ir.model.access.csv",
        "security/rules.xml",
        "data/pan_closing_template.xml",
        "report/pan_year_report.xml",
        "wizards/pan_closing_close_views.xml",
        "wizards/pan_year_report_views.xml",
        "views/pan_closing_views.xml",
        "views/pan_closing_template_views.xml",
        "views/pan_return_due_views.xml",
        "views/menus.xml",
    ],
    "installable": True,
}
