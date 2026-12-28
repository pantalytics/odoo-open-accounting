# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).


def post_init_hook(env):
    """Companies that have the Dutch chart already"""
    env["account.chart.template"]._pan_kor_add_taxes(env["res.company"].search([]))
