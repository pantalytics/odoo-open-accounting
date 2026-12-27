# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import Command
from odoo.tests import tagged

from .common import FEB, IntrastatCommon


@tagged("post_install", "-at_install")
class TestIntrastatOrders(IntrastatCommon):
    """What the receipts and deliveries of an order say"""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for group in (
            "sales_team.group_sale_manager",
            "purchase.group_purchase_manager",
            "stock.group_stock_manager",
        ):
            cls.env.user.group_ids |= cls.env.ref(group)

    def _order(self, quantity=4, price=50, deliver=True, extra=()):
        order = self.env["sale.order"].create(
            {
                "partner_id": self.german.id,
                "company_id": self.company.id,
                "order_line": [
                    Command.create(
                        {
                            "product_id": self.lamp.id,
                            "product_uom_qty": quantity,
                            "price_unit": price,
                            "tax_ids": [Command.clear()],
                        }
                    ),
                    *extra,
                ],
            }
        )
        order.action_confirm()
        if deliver:
            self._transfer(order.picking_ids)
        return order

    def _transfer(self, picking, quantity=None):
        for move in picking.move_ids:
            move.quantity = move.product_uom_qty if quantity is None else quantity
            move.picked = True
        picking.with_context(skip_backorder=True)._action_done()

    def _bill(self, order):
        invoice = order._create_invoices()
        invoice.write({"invoice_date": FEB, "date": FEB})
        invoice.action_post()
        return invoice

    def _refund(self, invoice, quantity, price=None):
        refund = invoice._reverse_moves([{"invoice_date": FEB, "date": FEB}])
        refund.invoice_line_ids.quantity = quantity
        if price is not None:
            refund.invoice_line_ids.price_unit = price
        refund.action_post()
        return refund

    def _amounts(self, flow):
        lines = self._declaration(flow).computation_line_ids
        return sum(lines.mapped("amount_company_currency")), sum(lines.mapped("weight"))

    def test_returned(self):
        order = self._order()
        invoice = self._bill(order)
        wizard = (
            self.env["stock.return.picking"]
            .with_context(
                active_ids=order.picking_ids.ids,
                active_id=order.picking_ids.id,
                active_model="stock.picking",
            )
            .create({})
        )
        wizard.product_return_moves.quantity = 1
        self._transfer(wizard._create_return())
        refund = self._refund(invoice, 1)
        self.assertEqual(refund.invoice_line_ids._pan_intrastat_refund_kind(), "return")
        self.assertEqual(self._amounts("dispatches"), (200, 10))
        self.assertEqual(self._amounts("arrivals"), (50, 2.5))

    def test_lower_price(self):
        """All four delivered, none came back, one credited"""
        invoice = self._bill(self._order())
        refund = self._refund(invoice, 1, 30)
        self.assertEqual(refund.invoice_line_ids._pan_intrastat_refund_kind(), "price")
        self.assertEqual(self._amounts("dispatches"), (170, 10))
        self.assertEqual(self._amounts("arrivals"), (0, 0))

    def test_invoiced_too_much(self):
        """Invoiced 4, delivered 3"""
        self.lamp.invoice_policy = "order"
        order = self._order(deliver=False)
        invoice = self._bill(order)
        self._transfer(order.picking_ids, 3)
        refund = self._refund(invoice, 1)
        self.assertEqual(refund.invoice_line_ids._pan_intrastat_refund_kind(), "cancel")
        self.assertEqual(self._amounts("dispatches"), (150, 7.5))

    def test_dropshipped(self):
        """From the vendor to the customer: not over our border"""
        route = self.env.ref(
            "stock_dropshipping.route_drop_shipping", raise_if_not_found=False
        )
        if not route:
            self.skipTest("Dropshipping is not installed")
        self.lamp.write(
            {
                "route_ids": [Command.set(route.ids)],
                "seller_ids": [
                    Command.create({"partner_id": self.belgian.id, "price": 20})
                ],
            }
        )
        order = self._order(deliver=False)
        purchase = order._get_purchase_orders()
        purchase.button_confirm()
        self._transfer(purchase.picking_ids)
        self._bill(order)
        self.assertTrue(purchase.picking_ids.move_ids._is_dropshipped())
        self.assertEqual(self._amounts("dispatches"), (0, 0))

    def test_down_payment(self):
        """Nothing crossed the border yet; with the goods the whole value counts"""
        order = self._order(deliver=False)
        wizard = (
            self.env["sale.advance.payment.inv"]
            .with_context(active_ids=order.ids, active_model="sale.order")
            .create({"advance_payment_method": "fixed", "fixed_amount": 80})
        )
        wizard.create_invoices()
        order.invoice_ids.write({"invoice_date": FEB, "date": FEB})
        order.invoice_ids.action_post()
        self.assertEqual(self._amounts("dispatches"), (0, 0))
        self._transfer(order.picking_ids)
        invoice = order._create_invoices(final=True)
        invoice.write({"invoice_date": FEB, "date": FEB})
        invoice.action_post()
        self.assertEqual(invoice.amount_untaxed, 120)
        declaration = self._declaration(revision=2)
        found = declaration.computation_line_ids
        self.assertEqual(sum(found.mapped("amount_company_currency")), 200)
