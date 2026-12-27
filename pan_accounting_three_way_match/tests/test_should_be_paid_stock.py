# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""With receipts: purchase_stock counts what came in."""

from odoo.tests import new_test_user, tagged

from .common import MatchCommon


@tagged("post_install", "-at_install")
class TestShouldBePaidStock(MatchCommon):
    def setUp(self):
        super().setUp()
        method = self.env["purchase.order.line"]._fields["qty_received_method"]
        if "stock_moves" not in method.get_values(self.env):
            self.skipTest("purchase_stock is not installed")
        self.line = self.order((self.goods, 10, 5)).order_line
        self.assertEqual(self.line.qty_received_method, "stock_moves")

    def back(self, picking, quantity, to_refund):
        wizard = (
            self.env["stock.return.picking"]
            .with_context(active_id=picking.id, active_model="stock.picking")
            .create({})
        )
        wizard.product_return_moves.write(
            {"quantity": quantity, "to_refund": to_refund}
        )
        back = self.env["stock.picking"].browse(
            wizard.action_create_returns()["res_id"]
        )
        back.move_ids.write({"quantity": quantity, "picked": True})
        back._action_done()
        return back

    def test_receipt_and_backorder(self):
        """The warehouse has no rights on bills, and the bill follows its receipt."""
        bill = self.bill((self.line, 10, 5))
        self.assertAnswer(bill, "no")
        user = new_test_user(self.env, "warehouse", groups="stock.group_stock_user")
        picking = self.line.order_id.picking_ids
        picking.move_ids.write({"quantity": 6, "picked": True})
        picking.with_user(user)._action_done()
        self.env.flush_all()
        self.assertAnswer(bill, "exception", "received 6")
        self.receive(self.line, 4)
        self.assertAnswer(bill, "yes")

    def test_return(self):
        picking = self.receive(self.line, 10)
        bill = self.bill((self.line, 10, 5))
        self.assertAnswer(bill, "yes")
        # Exchanged: the vendor sends new ones
        self.back(picking, 3, to_refund=False)
        self.assertAnswer(bill, "yes")
        self.back(picking, 4, to_refund=True)
        self.assertEqual(self.line.qty_received, 6)
        self.assertAnswer(bill, "exception", "received 6")
        refund = bill._reverse_moves([{"invoice_date": "2026-06-20"}])
        refund.invoice_line_ids.quantity = 4
        refund.action_post()
        self.assertAnswer(bill, "yes")

    def test_received_in_another_unit(self):
        line = self.order(
            (self.goods, 2, 60, {"product_uom_id": self.dozen.id})
        ).order_line
        bill = self.bill((line, 24, 5, {"product_uom_id": self.unit.id}))
        self.receive(line, 1)
        self.assertAnswer(bill, "exception", "received 1")
        self.receive(line, 1)
        self.assertAnswer(bill, "yes")

    def test_received_one_by_one(self):
        """Each is 0.08 of a dozen, and twelve of them are 0.96. That is Inventory's
        rounding, nothing is missing."""
        line = self.order(
            (self.goods, 1, 60, {"product_uom_id": self.dozen.id})
        ).order_line
        bill = self.bill((line, 1, 60))
        for number in range(12):
            self.assertAnswer(bill, "exception" if number else "no")
            self.receive(line, 1 / 12)
        self.assertLess(line.qty_received, 1)
        self.assertAnswer(bill, "yes")
