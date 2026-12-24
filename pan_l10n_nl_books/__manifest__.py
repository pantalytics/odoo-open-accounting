# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
{
    "name": "Dutch Bookkeeping",
    "summary": "VAT return, ICP declaration and XAF audit file for Odoo Community",
    "version": "19.0.1.6.0",
    "category": "Accounting/Localizations",
    "author": "Pantalytics",
    "website": "https://github.com/pantalytics/odoo-open-accounting",
    "license": "LGPL-3",
    "depends": [
        "l10n_nl",
        # OCA/l10n-netherlands 19.0: the btw-aangifte (rubrieken 1a to 5g)
        "l10n_nl_tax_statement",
        # OCA/l10n-netherlands 18.0, ported to 19.0 in this repository
        "l10n_nl_xaf_auditfile_export",
        # OCA/account-financial-reporting 19.0: general ledger, trial balance
        "account_financial_report",
    ],
    "data": [
        "security/ir.model.access.csv",
        "security/rules.xml",
        "report/tax_statement_templates.xml",
        "wizards/vat_confirm_views.xml",
        "views/l10n_nl_vat_statement_views.xml",
        "views/menus.xml",
        "views/res_config_settings_views.xml",
        "views/validate_account_move_views.xml",
    ],
    "post_init_hook": "post_init_hook",
    "installable": True,
    "application": False,
}
