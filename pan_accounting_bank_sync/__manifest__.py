# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
{
    "name": "Accounting: Bank Synchronization",
    "summary": "Fetches the transactions of a bank account through Ponto or GoCardless",
    "version": "19.0.1.0.0",
    "category": "Accounting/Accounting",
    "author": "Pantalytics",
    "website": "https://github.com/pantalytics/odoo-open-accounting",
    "license": "LGPL-3",
    "depends": [
        "pan_accounting",
        # OCA/bank-statement-import: the connection with the bank
        "account_statement_import_online_ponto",
        "account_statement_import_online_gocardless",
    ],
    "data": [
        "security/ir.model.access.csv",
        "wizards/pan_bank_connect_views.xml",
        "views/online_bank_statement_provider_views.xml",
        "views/account_journal_dashboard_views.xml",
    ],
    "uninstall_hook": "uninstall_hook",
    "installable": True,
}
