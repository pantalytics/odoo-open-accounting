# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
{
    "name": "Accounting: Deferred Revenue and Expenses",
    "summary": "Spreads an invoice or a bill over the months it is about",
    "version": "19.0.1.0.0",
    "category": "Accounting/Accounting",
    "author": "Pantalytics",
    "website": "https://github.com/pantalytics/odoo-open-accounting",
    "license": "LGPL-3",
    "depends": [
        "pan_accounting",
        # OCA/account-closing: a start and an end date on the lines of an invoice
        "account_invoice_start_end_dates",
    ],
    "data": [
        "security/ir.model.access.csv",
        "security/rules.xml",
        "views/pan_deferral_line_views.xml",
        "views/account_move_views.xml",
        "views/res_config_settings_views.xml",
        "wizards/pan_deferral_cutoff_views.xml",
    ],
    "post_init_hook": "post_init_hook",
    "uninstall_hook": "uninstall_hook",
    "installable": True,
}
