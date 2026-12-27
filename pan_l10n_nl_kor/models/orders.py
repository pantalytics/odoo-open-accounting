# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""Orders, and assets: these apps are not needed here, so their methods are patched where
they are installed, as pan_l10n_nl_books does."""

from functools import wraps

from odoo import fields, models


def _of_order(compute):
    """The taxes of order lines, by the day of the order"""

    @wraps(compute)
    def _compute(self):
        compute(self)
        for line in self:
            company = line.company_id or line.order_id.company_id
            if not line.tax_ids or not company.sudo().root_id.pan_kor_start:
                continue
            day = fields.Datetime.context_timestamp(
                line, line.order_id.date_order or fields.Datetime.now()
            ).date()
            # On a line that is not saved these are copies
            old = line.tax_ids._origin
            taxes = company._pan_kor_map(old, day)
            if taxes != old:
                line.tax_ids = taxes

    _compute.pan_kor_origin = compute
    # An earlier patch looks for its own mark
    _compute.pan_origin = getattr(compute, "pan_origin", compute)
    return _compute


def _of_asset(prepare):
    """VAT that is not deducted is a part of what an asset cost"""

    @wraps(prepare)
    def _prepare(self, aml):
        vals = prepare(self, aml)
        schemes = aml.company_id._pan_kor_position().tax_ids
        for tax in aml.tax_ids & schemes:
            if tax.amount_type == "percent" and "purchase_value" in vals:
                currency = aml.company_id.currency_id
                vals["purchase_value"] += currency.round(aml.balance * tax.amount / 100)
        return vals

    _prepare.pan_kor_origin = prepare
    return _prepare


PATCHES = (
    ("sale.order.line", "_compute_tax_ids", _of_order),
    ("purchase.order.line", "_compute_tax_id", _of_order),
    ("account.move", "_prepare_asset_vals", _of_asset),
)


class AccountFiscalPosition(models.Model):
    _inherit = "account.fiscal.position"

    def _register_hook(self):
        super()._register_hook()
        for model, name, patch in PATCHES:
            Model = self.env.registry.get(model)
            method = Model and getattr(Model, name, None)
            if method and not hasattr(method, "pan_kor_origin"):
                setattr(Model, name, patch(method))
