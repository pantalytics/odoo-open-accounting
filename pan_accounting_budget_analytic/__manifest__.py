# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
{
    "name": "Accounting: Analytic Budgets",
    "summary": "Budgets per analytic account: achieved, committed and theoretical amounts, revisions, periodic budgets and a report",
    "version": "19.0.1.0.0",
    "category": "Accounting/Accounting",
    "author": "Pantalytics",
    "website": "https://github.com/pantalytics/odoo-open-accounting",
    "license": "LGPL-3",
    "depends": ["pan_accounting"],
    "data": [
        "security/ir.model.access.csv",
        "security/rules.xml",
        "wizards/pan_budget_generate_views.xml",
        "views/pan_budget_report_views.xml",
        "views/crossovered_budget_views.xml",
        "views/menus.xml",
    ],
    "post_init_hook": "post_init_hook",
    "uninstall_hook": "uninstall_hook",
    "installable": True,
}
