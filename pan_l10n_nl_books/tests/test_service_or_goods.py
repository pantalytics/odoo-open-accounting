# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""Odoo gives every product the taxes of the company, which are for goods. The type of the
product says what a sale or purchase across the border is."""

from odoo import Command
from odoo.tests import tagged
from odoo.tools import html2plaintext

from .test_tax_rules import TaxRulesCommon


@tagged("post_install", "-at_install")
class TestServiceOrGoods(TaxRulesCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.service, cls.goods = cls.env["product.product"].create(
            [{"name": "Hosting", "type": "service"}, {"name": "Screw", "type": "consu"}]
        )

    def _move(self, move_type, partner, products, price=1000, **values):
        move = self._draft(move_type, partner, [])
        move.invoice_line_ids = [
            Command.create({"product_id": p.id, "price_unit": price, **values})
            for p in products
        ]
        return move

    def _without_product(self, name):
        """With the tax of its account"""
        account = self.company_data["default_account_expense"]
        account.tax_ids = self._ref("btw_21_buy")
        bill = self._draft("in_invoice", self.partner_us, [])
        bill.invoice_line_ids = [
            Command.create({"name": name, "price_unit": 100, "account_id": account.id})
        ]
        return bill

    def _tax(self, *xmlids):
        return self.env["account.tax"].union(*(self._ref(x) for x in xmlids))

    def test_products_start_with_the_tax_for_goods(self):
        self.assertEqual(self.service.taxes_id, self._ref("btw_21"))
        self.assertEqual(self.service.supplier_taxes_id, self._ref("btw_21_buy"))

    def test_nl_vat_34_service_from_outside_the_eu(self):
        for permit in (False, True):
            with self.subTest(permit=permit), self.cr.savepoint() as savepoint:
                self.company.pan_article_23 = permit
                self.env.invalidate_all()
                bill = self._move("in_invoice", self.partner_us, self.service)
                self.assertEqual(bill.invoice_line_ids.tax_ids, self._tax("btw_E2_d"))
                bill.action_post()
                self.assertEqual(self._rubrieken(), {"4a": (1000, 210), "5b": (0, 210)})
                savepoint.rollback()
                self.env.invalidate_all()

    def test_nl_vat_31_goods_from_outside_the_eu(self):
        bill = self._move("in_invoice", self.partner_us, self.goods)
        self.assertEqual(bill.invoice_line_ids.tax_ids, self._tax("pan_btw_invoer"))

    def test_eu_srv_01_service_to_a_business_in_the_eu(self):
        invoice = self._move("out_invoice", self.customer_de, self.service | self.goods)
        self.assertEqual(
            invoice.invoice_line_ids.mapped("tax_ids.name"),
            ["0% EX EU S", "0% EX EU G"],
        )
        invoice.action_post()
        icp = self._statement().pan_icp_line_ids
        self.assertEqual((icp.amount_goods, icp.amount_services), (1000, 1000))
        html = self.env["ir.actions.report"]._render_qweb_html(
            "account.report_invoice", invoice.ids
        )[0]
        self.assertIn("Btw verlegd", html2plaintext(html.decode()))

    def test_nl_vat_20_service_outside_the_eu(self):
        self._move(
            "out_invoice", self.partner_us, self.service | self.goods, price=100
        ).action_post()
        self.assertEqual(self._rubrieken(), {"3a": (100, 0)})

    def test_at_home_nothing_changes(self):
        """A combo has no tax: its products are lines of their own"""
        combo = self.goods.copy({"name": "Menu"})
        combo.type = "combo"
        invoice = self._move("out_invoice", self.customer_nl, self.service)
        self.assertEqual(invoice.invoice_line_ids.tax_ids, self._ref("btw_21"))
        bill = self._move("in_invoice", self.vendor_nl, self.service)
        self.assertEqual(bill.invoice_line_ids.tax_ids, self._ref("btw_21_buy"))
        invoice = self._move("out_invoice", self.partner_us, combo)
        self.assertFalse(invoice.invoice_line_ids.tax_ids)

    def test_what_somebody_chose_stays(self):
        """On the line, on the product, and a line without a product"""
        chosen = self._ref("btw_X1")
        invoice = self._move(
            "out_invoice", self.partner_us, self.service, tax_ids=chosen.ids
        )
        invoice.invoice_line_ids.quantity = 2
        self.assertEqual(invoice.invoice_line_ids.tax_ids, chosen)
        self.goods.taxes_id = self._ref("btw_21_d")
        invoice = self._move("out_invoice", self.partner_us, self.goods)
        self.assertEqual(invoice.invoice_line_ids.tax_ids, self._ref("pan_btw_X1_d"))
        bill = self._without_product("x")
        self.assertEqual(bill.invoice_line_ids.tax_ids, self._ref("pan_btw_invoer"))

    def test_nl_vat_34_import_that_may_be_a_service(self):
        """0% Import is on no rubriek: say so while nothing came from the customs"""
        bill = self._without_product("SaaS")
        bill.action_post()
        self.assertIn(bill.name, self._statement().pan_check_messages)
        self._book("in_invoice", self.vendor_nl, 21, self._ref("pan_btw_douane"))
        self.assertTrue(self._statement().pan_ready)
        bill = self._move(
            "in_invoice",
            self.partner_us,
            self.service,
            tax_ids=self._ref("pan_btw_invoer").ids,
        )
        bill.action_post()
        self.assertIn(bill.name, self._statement().pan_check_messages)

    def test_import_with_another_customs_tax(self):
        """The small businesses scheme (KOR) has one of its own, that is all cost"""
        bill = self._without_product("Parts")
        bill.action_post()
        self.assertIn(bill.name, self._statement().pan_check_messages)
        cost = self._ref("pan_btw_douane").copy({"name": "Customs VAT as cost"})
        tax_items = cost.repartition_line_ids.filtered(
            lambda line: line.repartition_type == "tax"
        )
        tax_items.write({"account_id": False, "tag_ids": [Command.clear()]})
        self._book("in_invoice", self.vendor_nl, 21, cost)
        self.assertNotIn(bill.name, self._statement().pan_check_messages or "")

    # Orders: only where Sales and Purchase are installed ------------------------

    def test_sale_order(self):
        self._needs("sale", "sales_team.group_sale_manager")
        order = self.env["sale.order"].create(
            {
                "partner_id": self.customer_de.id,
                "order_line": [
                    Command.create({"product_id": p.id, "price_unit": 100})
                    for p in (self.service, self.goods)
                ],
            }
        )
        services, goods = order.order_line
        self.assertEqual(services.tax_ids, self._ref("btw_X0_diensten"))
        self.assertEqual(goods.tax_ids, self._ref("btw_X0_producten"))
        order.partner_id = self.partner_us
        order.action_update_taxes()
        self.assertEqual(services.tax_ids, self._ref("pan_btw_X1_d"))
        self.assertEqual(goods.tax_ids, self._ref("btw_X1"))
        services.tax_ids = self._ref("btw_X1")
        services.product_uom_qty = 3
        order.action_confirm()
        (self.service | self.goods).invoice_policy = "order"
        invoice = order._create_invoices()
        self.assertEqual(invoice.invoice_line_ids.tax_ids, self._ref("btw_X1"))

    def test_purchase_order(self):
        self._needs("purchase", "purchase.group_purchase_manager")
        order = self.env["purchase.order"].create(
            {
                "partner_id": self.partner_us.id,
                "order_line": [
                    Command.create({"product_id": p.id, "price_unit": 100})
                    for p in (self.service, self.goods)
                ],
            }
        )
        services, goods = order.order_line
        self.assertEqual(services.tax_ids, self._ref("btw_E2_d"))
        self.assertEqual(goods.tax_ids, self._ref("pan_btw_invoer"))
        order.partner_id = self.vendor_de
        order.fiscal_position_id = self._ref("fiscal_position_template_eu")
        order._compute_tax_id()
        self.assertEqual(services.tax_ids, self._ref("btw_I_21_d"))
        self.assertEqual(goods.tax_ids, self._ref("btw_I_21"))

    def test_service_bought_for_a_sale_order(self):
        self._needs(
            "sale_purchase",
            "sales_team.group_sale_manager",
            "purchase.group_purchase_manager",
        )
        self.service.seller_ids = [
            Command.create({"partner_id": self.partner_us.id, "price": 50})
        ]
        self.service.with_company(self.company).service_to_purchase = True
        order = self.env["sale.order"].create(
            {
                "partner_id": self.customer_nl.id,
                "order_line": [Command.create({"product_id": self.service.id})],
            }
        )
        order.action_confirm()
        line = self.env["purchase.order.line"].search(
            [("product_id", "=", self.service.id)]
        )
        self.assertEqual(line.tax_ids, self._ref("btw_E2_d"))

    def test_nl_vat_73_e_invoice_with_goods_and_a_service_outside_the_eu(self):
        """One file for both, with the VAT number of the seller"""
        self.partner_us.write({"street": "1 Road", "city": "Boston", "zip": "02101"})
        self.company.write({"street": "Dam 1", "city": "Amsterdam", "zip": "1012 JS"})
        for products in (self.service, self.service | self.goods):
            invoice = self._move("out_invoice", self.partner_us, products)
            invoice.action_post()
            xml, errors = self.env["account.edi.xml.ubl_bis3"]._export_invoice(invoice)
            self.assertNotIn("split your invoice", " ".join(errors))
            self.assertNotIn("Service outside scope", " ".join(errors))
            self.assertIn("NL000099998B57", xml.decode())
            self.assertIn("VATEX-EU-G", xml.decode())
