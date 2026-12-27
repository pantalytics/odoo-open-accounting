# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
{
    "name": "Accounting: Analytic Budgets for Purchase Orders",
    "summary": "What is ordered and not billed yet, in the analytic budgets",
    "version": "19.0.1.0.0",
    "category": "Hidden",
    "author": "Pantalytics",
    "website": "https://github.com/pantalytics/odoo-open-accounting",
    "license": "LGPL-3",
    "depends": ["pan_accounting_budget_analytic", "purchase"],
    "data": ["views/purchase_order_views.xml"],
    "pre_init_hook": "pre_init_hook",
    "post_init_hook": "post_init_hook",
    # Purchase orders belong in a budget as soon as there are both.
    "auto_install": True,
    "installable": True,
}
