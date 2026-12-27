# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
{
    "name": "Accounting: Netting",
    "summary": "What a customer owes against what you owe the same company as a vendor, also in a foreign currency",
    "version": "19.0.1.0.0",
    "category": "Accounting/Accounting",
    "author": "Pantalytics",
    "website": "https://github.com/pantalytics/odoo-open-accounting",
    "license": "LGPL-3",
    "depends": [
        "pan_accounting",
        # OCA/account-financial-tools
        "account_netting",
    ],
    "data": ["wizards/account_move_make_netting_views.xml"],
    "installable": True,
}
