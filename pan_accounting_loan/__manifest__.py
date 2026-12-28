# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
{
    "name": "Accounting: Loans",
    "summary": "Loans with their schedule, and the entries that come from it",
    "version": "19.0.1.0.0",
    "category": "Accounting/Accounting",
    "author": "Pantalytics",
    "website": "https://github.com/pantalytics/odoo-open-accounting",
    "license": "LGPL-3",
    "depends": ["pan_accounting"],
    "data": [
        "security/ir.model.access.csv",
        "security/rules.xml",
        "wizards/pan_loan_compute_views.xml",
        "wizards/pan_loan_repay_views.xml",
        "views/pan_loan_views.xml",
        "views/pan_loan_line_views.xml",
        "views/account_move_views.xml",
        "views/menus.xml",
    ],
    "uninstall_hook": "uninstall_hook",
    # Part of Open Accounting: comes with it.
    "auto_install": True,
    "installable": True,
}
