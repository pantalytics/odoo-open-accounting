# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
{
    "name": "Accounting: 3-Way Matching",
    "summary": "Pay a vendor bill only for what was ordered and came in",
    "version": "19.0.1.0.0",
    "category": "Accounting/Accounting",
    "author": "Pantalytics",
    "website": "https://github.com/pantalytics/odoo-open-accounting",
    "license": "LGPL-3",
    # What came in is the received quantity on the order line: typed by hand, or counted
    # from the receipts when purchase_stock is installed.
    "depends": ["pan_accounting", "purchase"],
    "data": [
        "views/account_move_views.xml",
        "views/account_payment_line_views.xml",
        "views/res_config_settings_views.xml",
        "wizards/account_payment_register_views.xml",
    ],
    "pre_init_hook": "pre_init_hook",
    "installable": True,
}
