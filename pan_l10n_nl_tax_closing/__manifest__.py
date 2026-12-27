# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
{
    "name": "Dutch Bookkeeping: Tax Closing",
    "summary": "Posting the Dutch VAT return books what is to be paid or reclaimed",
    "version": "19.0.1.0.0",
    "category": "Accounting/Localizations",
    "author": "Pantalytics",
    "website": "https://github.com/pantalytics/odoo-open-accounting",
    "license": "LGPL-3",
    "depends": ["pan_l10n_nl_books", "pan_accounting_tax_closing"],
    "data": ["views/l10n_nl_vat_statement_views.xml"],
    # Two modules that are there already work together. It books nothing by itself.
    "auto_install": True,
    "installable": True,
}
