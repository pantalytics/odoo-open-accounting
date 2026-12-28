# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
{
    "name": "Netherlands: Intrastat",
    "summary": "The Intrastat file of the CBS, and a comparison with the VAT return",
    "version": "19.0.1.0.0",
    "category": "Accounting/Localizations",
    "author": "Pantalytics",
    "website": "https://github.com/pantalytics/odoo-open-accounting",
    "license": "LGPL-3",
    "depends": ["pan_accounting_intrastat", "l10n_nl"],
    "external_dependencies": {"python": ["xlsxwriter"]},
    "data": [
        "security/ir.model.access.csv",
        "data/intrastat_transaction.xml",
        "views/pan_l10n_nl_intrastat_vat_views.xml",
        "views/intrastat_product_declaration_views.xml",
    ],
    "installable": True,
}
