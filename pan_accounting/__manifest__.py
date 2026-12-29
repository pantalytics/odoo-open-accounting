# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
{
    "name": "Accounting",
    "summary": "Bank reconciliation, statement import, financial reports, assets, follow-up, payment orders and budgets for Odoo Community",
    "version": "19.0.1.5.5",
    "category": "Accounting/Accounting",
    "author": "Pantalytics",
    "website": "https://github.com/pantalytics/odoo-open-accounting",
    "description": """
<h3>Open source and community</h3>
<p>Open Accounting is open source (LGPL-3). Discuss, report issues and contribute on GitHub:</p>
<ul>
<li><a href="https://github.com/pantalytics/odoo-open-accounting" target="_blank">Repository</a></li>
<li><a href="https://github.com/pantalytics/odoo-open-accounting/issues" target="_blank">Issues</a></li>
<li><a href="https://github.com/pantalytics/odoo-open-accounting/discussions" target="_blank">Discussions</a></li>
<li><a href="https://github.com/pantalytics/odoo-open-accounting/pulls" target="_blank">Pull requests</a></li>
<li><a href="https://github.com/pantalytics/odoo-open-accounting/blob/19.0/CONTRIBUTING.md" target="_blank">CONTRIBUTING.md</a></li>
</ul>
""",
    "license": "LGPL-3",
    "depends": [
        "account",
        "pan_accounting_prepare",
        # OCA/account-reconcile: match bank transactions with invoices
        "account_reconcile_oca",
        # OCA/bank-statement-import: CAMT.053, OFX, CSV and Excel files
        "account_statement_import_camt",
        "account_statement_import_ofx",
        "account_statement_import_sheet_file",
        "account_statement_import_sheet_file_xlsx",
        "account_statement_import_file_reconcile_oca",
        # OCA/account-financial-reporting: ledgers, trial balance, aged balance
        "account_financial_report",
        # OCA/mis-builder: profit and loss, balance sheet
        "mis_builder",
        # OCA/account-financial-tools: assets, fiscal years, lock dates
        "account_asset_management",
        "account_fiscal_year",
        "account_lock_date_update",
        # OCA/credit-control: payment follow-up
        "account_credit_control",
        # OCA/bank-payment-alternative: payment orders and the SEPA file
        "account_payment_sepa_credit_transfer",
        # OCA/account-budgeting
        "account_budget_oca",
    ],
    "data": [
        "security/ir.model.access.csv",
        "security/rules.xml",
        "data/ir_cron.xml",
        "data/mis_reports.xml",
        "views/menus.xml",
        "views/account_move_views.xml",
        "views/labels.xml",
        "views/account_statement_import_views.xml",
    ],
    "assets": {
        "web.assets_backend": ["pan_accounting/static/src/reconcile_phone.scss"],
    },
    "post_init_hook": "post_init_hook",
    "uninstall_hook": "uninstall_hook",
    "installable": True,
    "application": True,
}
