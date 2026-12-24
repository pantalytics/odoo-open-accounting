# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""Odoo gives every product the taxes of the company, which are for goods. Across the
border a service has another rubriek, so where a fiscal position replaces the tax of a
service, it replaces the one for services. Lines say so with the context
pan_service; the tax on the product, and so a sale at home, stays as it is."""

from functools import wraps

from odoo import models

# The tax for goods, and the same rate for services
SERVICES = {
    "btw_0": "btw_0_d",
    "btw_9": "btw_9_d",
    "btw_21": "btw_21_d",
    "btw_overig": "btw_overig_d",
    "btw_9_buy": "btw_9_buy_d",
    "btw_21_buy": "btw_21_buy_d",
}
# Delivery and discounts are products of type service, but follow the goods
FOLLOW_THE_GOODS = ("is_delivery", "is_reward_line")


def _of_lines(compute):
    """The taxes of order lines, those of a service apart"""

    @wraps(compute)
    def _compute(self):
        services = self.filtered(
            lambda line: (
                line.product_id.type == "service"
                and not any(f in line._fields and line[f] for f in FOLLOW_THE_GOODS)
            )
        )
        compute(self - services)
        compute(services.with_context(pan_service=True))

    _compute.pan_origin = compute
    return _compute


def _of_purchase(prepare):
    """The taxes of a service bought for a sale order"""

    @wraps(prepare)
    def _prepare(self, supplierinfo, purchase_order):
        order = purchase_order.with_context(pan_service=True)
        return prepare(self, supplierinfo, order)

    _prepare.pan_origin = prepare
    return _prepare


# Sales and Purchase are not needed here, so these are patched where they are installed
PATCHES = (
    ("sale.order.line", "_compute_tax_ids", _of_lines),
    ("purchase.order.line", "_compute_tax_id", _of_lines),
    ("sale.order.line", "_purchase_service_get_price_unit_and_taxes", _of_purchase),
)


class AccountFiscalPosition(models.Model):
    _inherit = "account.fiscal.position"

    def map_tax(self, taxes):
        if self.env.context.get("pan_service") and self.tax_map:
            taxes = taxes._pan_for_services(self.tax_map)
        return super().map_tax(taxes)

    def _register_hook(self):
        super()._register_hook()
        for model, name, patch in PATCHES:
            Model = self.env.registry.get(model)
            method = Model and getattr(Model, name, None)
            if method and not hasattr(method, "pan_origin"):
                setattr(Model, name, patch(method))


class AccountTax(models.Model):
    _inherit = "account.tax"

    def _pan_for_services(self, replaced):
        """The same rate for services, where that is among the replaced taxes"""
        find = self.env["ir.model.data"].sudo()._xmlid_to_res_id
        ids = []
        for tax in self:
            company, found = tax.sudo().company_id, tax.id
            if company.chart_template == "nl":
                for goods, service in SERVICES.items():
                    if tax.id == find(f"account.{company.id}_{goods}"):
                        found = find(f"account.{company.id}_{service}")
            ids.append(found if found in replaced else tax.id)
        return self.browse(ids)


class AccountMoveLine(models.Model):
    _inherit = "account.move.line"

    def _get_computed_taxes(self):
        if self.product_id.type != "service":
            return super()._get_computed_taxes()
        line = self.with_context(pan_service=True)
        taxes = super(AccountMoveLine, line)._get_computed_taxes()
        return taxes and taxes.with_env(self.env)
