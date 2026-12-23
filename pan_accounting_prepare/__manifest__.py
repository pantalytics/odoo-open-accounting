# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
{
    "name": "Accounting: Prepare Payment Methods",
    "summary": "Lets Accounting install on a database that has removed payment methods",
    "version": "19.0.1.0.0",
    "category": "Hidden",
    "author": "Pantalytics",
    "website": "https://github.com/pantalytics/odoo-open-accounting",
    "license": "LGPL-3",
    # Only account: it has to come before OCA's account_payment_base_oca.
    "depends": ["account"],
    "pre_init_hook": "pre_init_hook",
    "installable": True,
}
