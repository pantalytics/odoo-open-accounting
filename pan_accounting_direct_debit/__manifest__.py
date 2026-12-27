# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
{
    "name": "Accounting: SEPA Direct Debit",
    "summary": "Collect customer invoices: mandates, pain.008 file, bank statement and returned collections",
    "version": "19.0.1.0.0",
    "category": "Accounting/Accounting",
    "author": "Pantalytics",
    "website": "https://github.com/pantalytics/odoo-open-accounting",
    "license": "LGPL-3",
    "depends": [
        "pan_accounting",
        # OCA/bank-payment-alternative: mandates and the file for the bank
        "account_payment_sepa_direct_debit",
        # OCA/account-payment: the entry of a payment that the bank took back
        "account_payment_return",
    ],
    "data": [
        "security/ir.model.access.csv",
        "security/rules.xml",
        "data/payment_return_reason.xml",
        "views/account_banking_mandate_views.xml",
        "views/account_move_views.xml",
        "views/account_payment_views.xml",
        "views/payment_return_views.xml",
        "views/report_invoice.xml",
        "views/report_mandate.xml",
        "wizards/pan_collection_return_views.xml",
        "views/menus.xml",
    ],
    "post_init_hook": "post_init_hook",
    "uninstall_hook": "uninstall_hook",
    "installable": True,
}
