# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
{
    "name": "Accounting: Customer Statements",
    "summary": "OCA's partner statements in the menus and on the contact, by email, and the partner ledger",
    "version": "19.0.1.0.0",
    "category": "Accounting/Accounting",
    "author": "Pantalytics",
    "website": "https://github.com/pantalytics/odoo-open-accounting",
    "license": "LGPL-3",
    "depends": [
        "pan_accounting",
        # OCA/account-financial-reporting
        "partner_statement",
    ],
    "data": [
        "security/ir.model.access.csv",
        "data/mail_template.xml",
        "wizards/statement_views.xml",
        "wizards/pan_statement_send_views.xml",
        "views/statement_templates.xml",
        "report/partner_ledger.xml",
        "views/res_partner_views.xml",
        "views/menus.xml",
    ],
    "post_init_hook": "post_init_hook",
    "uninstall_hook": "uninstall_hook",
    "installable": True,
}
