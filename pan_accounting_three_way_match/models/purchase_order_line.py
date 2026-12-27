# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import models


class PurchaseOrderLine(models.Model):
    _inherit = "purchase.order.line"

    def _pan_unit_price(self):
        """The ordered price of one, less the discount and without tax. Not from the
        subtotal: that is rounded."""
        self.ensure_one()
        price = self.price_unit * (1 - self.discount / 100)
        if any(self.tax_ids.flatten_taxes_hierarchy().mapped("price_include")):
            quantity = self.product_qty or 1
            price = (
                self.tax_ids.compute_all(
                    price,
                    currency=self.currency_id,
                    quantity=quantity,
                    rounding_method="round_globally",
                )["total_excluded"]
                / quantity
            )
        return price

    def _pan_waits_for_receipt(self):
        """A service that is billed on ordered quantities is never received: nobody types
        that. The control policy on the product says so."""
        self.ensure_one()
        if self.is_downpayment or not self.qty_received_method:
            return False
        product = self.product_id
        return product.type != "service" or product.purchase_method == "receive"

    def _pan_received_slack(self):
        """Inventory rounds every receipt to the unit of the order: twelve receipts of one
        piece make 0.96 dozen. Half a digit for each receipt in another unit."""
        self.ensure_one()
        if self.qty_received_method != "stock_moves":
            return 0.0
        moves = self.move_ids.filtered(
            lambda move: (
                move.state == "done" and move.product_uom != self.product_uom_id
            )
        )
        return len(moves) * self.product_uom_id.rounding / 2
