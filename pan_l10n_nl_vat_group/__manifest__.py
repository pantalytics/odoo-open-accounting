# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
{
    "name": "Dutch Bookkeeping: VAT Group",
    "summary": "One VAT return for several companies (fiscale eenheid)",
    "version": "19.0.1.0.0",
    "category": "Accounting/Localizations",
    "author": "Pantalytics",
    "website": "https://github.com/pantalytics/odoo-open-accounting",
    "license": "LGPL-3",
    "depends": ["pan_l10n_nl_books"],
    "data": [
        "security/ir.model.access.csv",
        "security/rules.xml",
        "views/vat_group_views.xml",
        "views/l10n_nl_vat_statement_views.xml",
    ],
    "installable": True,
}
