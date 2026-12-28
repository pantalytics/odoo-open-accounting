# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import Command, fields

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

DAY = "2026-06-10"


class MatchCommon(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        cls.company.pan_three_way_match = True
        cls.eur = cls.setup_other_currency(
            "EUR", rates=[("2026-01-01", 0.8), ("2026-07-01", 0.5)]
        )
        cls.unit = cls.env.ref("uom.product_uom_unit")
        cls.dozen = cls.env.ref("uom.product_uom_dozen")
        cls.goods = cls.make_product("Bolts")
        cls.nuts = cls.make_product("Nuts")
        cls.freight = cls.make_product("Freight", type="service", policy="purchase")
        cls.hours = cls.make_product("Hours", type="service", policy="receive")

    @classmethod
    def make_product(cls, name, type="consu", policy="receive"):
        return cls.env["product.product"].create(
            {
                "name": name,
                "type": type,
                "purchase_method": policy,
                "uom_id": cls.env.ref("uom.product_uom_unit").id,
                "supplier_taxes_id": [Command.clear()],
            }
        )

    def order(self, *lines, currency=None, confirm=True, company=None, **vals):
        """lines: (product, quantity, price[, more values])"""
        company = company or self.company
        order = (
            self.env["purchase.order"]
            .with_company(company)
            .create(
                {
                    "partner_id": self.partner_a.id,
                    "company_id": company.id,
                    "currency_id": (currency or company.currency_id).id,
                    "date_order": "2026-06-01 10:00:00",
                    "order_line": [
                        Command.create(
                            {
                                "product_id": product.id,
                                "product_qty": quantity,
                                "price_unit": price,
                                "product_uom_id": self.unit.id,
                                "tax_ids": [Command.clear()],
                                **(more[0] if more else {}),
                            }
                        )
                        for product, quantity, price, *more in lines
                    ],
                    **vals,
                }
            )
        )
        if confirm:
            order.button_confirm()
        return order

    def receive(self, line, quantity):
        """What came in, whichever way the database counts it"""
        if line.qty_received_method != "stock_moves":
            line.qty_received += quantity
            return self.env["purchase.order"]
        picking = line.order_id.picking_ids.filtered(
            lambda p: p.state not in ("done", "cancel")
        )[:1]
        for move in picking.move_ids:
            move.quantity = (
                line.product_uom_id._compute_quantity(quantity, move.product_uom)
                if move.purchase_line_id == line
                else 0
            )
            move.picked = move.purchase_line_id == line
        picking.with_context(skip_backorder=False)._action_done()
        return picking

    def bill(
        self,
        *lines,
        day=DAY,
        post=True,
        currency=None,
        move_type="in_invoice",
        company=None,
        **vals,
    ):
        """lines: (line of an order or a name, quantity, price[, more values])"""
        company = company or self.company
        bill = (
            self.env["account.move"]
            .with_company(company)
            .create(
                {
                    "move_type": move_type,
                    "partner_id": self.partner_a.id,
                    "company_id": company.id,
                    "invoice_date": day,
                    "date": day,
                    "currency_id": (currency or company.currency_id).id,
                    "invoice_line_ids": [
                        Command.create(
                            {
                                "quantity": quantity,
                                "price_unit": price,
                                "tax_ids": [Command.clear()],
                                **(
                                    {"name": line}
                                    if isinstance(line, str)
                                    else {
                                        "purchase_line_id": line.id,
                                        "product_id": line.product_id.id,
                                        "product_uom_id": line.product_uom_id.id,
                                        "name": line.name,
                                    }
                                ),
                                **(more[0] if more else {}),
                            }
                        )
                        for line, quantity, price, *more in lines
                    ],
                    **vals,
                }
            )
        )
        if post:
            bill.action_post()
        return bill

    def pay(self, bill, **vals):
        return (
            self.env["account.payment.register"]
            .with_context(active_model="account.move", active_ids=bill.ids)
            .create({"payment_date": bill.invoice_date or fields.Date.today(), **vals})
            ._create_payments()
        )

    def assertAnswer(self, bill, answer, *words):
        self.assertEqual(
            bill.pan_should_be_paid, answer, bill.pan_should_be_paid_reason
        )
        for word in words:
            self.assertIn(word, bill.pan_should_be_paid_reason or "")
