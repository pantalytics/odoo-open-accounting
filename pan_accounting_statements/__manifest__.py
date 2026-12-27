# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
{
    "name": "Accounting: Cash Flow Statement and Executive Summary",
    "summary": "Where the cash went, and the figures that say how the company does",
    "version": "19.0.1.1.0",
    "category": "Accounting/Accounting",
    "author": "Pantalytics",
    "website": "https://github.com/pantalytics/odoo-open-accounting",
    "license": "LGPL-3",
    "depends": ["pan_accounting"],
    "data": ["data/mis_reports.xml", "data/cash_forecast.xml"],
    "uninstall_hook": "uninstall_hook",
    # Part of Open Accounting: comes with it.
    "auto_install": True,
    "installable": True,
}
