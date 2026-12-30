# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""NL-VAT-15 and 23: reverse charge, and 0% within the EU, need the VAT number of the
customer. A person who confirms is asked; what posts by itself leaves the invoice in
draft and goes on with the rest."""

from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import Form, tagged

from .test_tax_rules import TaxRulesCommon

BUTTON = {"disable_abnormal_invoice_detection": False, "validate_analytic": True}


@tagged("post_install", "-at_install")
class TestVatNumber(TaxRulesCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.nobody = cls.env["res.partner"].create(
            {"name": "Sans Numéro SARL", "country_id": cls.env.ref("base.fr").id}
        )

    def _invoice(self, tax="btw_X0_producten", partner=None, amount=10):
        invoice = self._draft("out_invoice", partner or self.nobody, [])
        invoice.invoice_line_ids = [
            Command.create(
                {"name": "x", "price_unit": amount, "tax_ids": self._ref(tax).ids}
            )
        ]
        return invoice

    def _to_do(self, invoice):
        return invoice.activity_ids.filtered(
            lambda a: a.summary == "VAT number missing"
        )

    def test_nl_vat_15_23_a_person_is_asked(self):
        for tax in ("btw_verk_0", "btw_X0_diensten", "btw_X0_producten"):
            for vat in (False, "/"):
                self.nobody.vat = vat
                invoice = self._invoice(tax)
                action = invoice.with_context(**BUTTON).action_post()
                self.assertEqual(invoice.state, "draft")
                self.assertFalse(self._to_do(invoice))
                wizard = self.env[action["res_model"]].browse(action["res_id"])
                self.assertEqual(wizard.pan_no_vat_partner_ids, self.nobody)
                self.assertIn("pan_no_vat_partner_ids", Form(wizard)._view["fields"])
                # A number that is applied for, a new car to a private person
                wizard.validate_move()
                self.assertEqual(invoice.state, "posted")

    def test_nl_vat_15_23_with_the_number(self):
        self.nobody.vat = "FR23334175221"
        invoice = self._invoice()
        self.assertFalse(invoice.with_context(**BUTTON).action_post())
        self.assertEqual(invoice.state, "posted")
        self.nobody.vat = False
        # A wrong invoice can always be credited, and other taxes need no number
        invoice._reverse_moves(cancel=True)
        self.assertEqual(invoice.payment_state, "reversed")
        self._book("out_invoice", self.nobody, 10, self._ref("btw_21"))
        self._book("in_invoice", self.nobody, 10, self._ref("btw_I_21"))

    def test_negative_invoice(self):
        """Odoo says what to do with it"""
        with self.assertRaisesRegex(UserError, "credit note"):
            self._invoice(amount=-10).with_context(**BUTTON).action_post()

    def test_five_together(self):
        """From the list: the others are posted, and this one is asked about"""
        good = [self._invoice("btw_21", self.customer_nl) for _i in range(4)]
        good = self.env["account.move"].union(*good)
        bad = self._invoice()
        action = (good | bad).action_validate_moves_with_confirmation()
        self.assertEqual(set(good.mapped("state")), {"posted"})
        self.assertEqual(bad.state, "draft")
        wizard = self.env[action["res_model"]].browse(action["res_id"])
        self.assertEqual(wizard.move_ids, bad)

    def test_posted_by_itself(self):
        """An import, a cron, a payment: once in draft, with one activity"""
        good, bad = self._invoice("btw_21", self.customer_nl), self._invoice()
        (good | bad).action_post()
        bad._post()
        self.assertEqual((good.state, bad.state), ("posted", "draft"))
        self.assertEqual(len(self._to_do(bad)), 1)
        self.assertFalse(self._to_do(good))
        self.nobody.vat = "FR23334175221"
        bad.action_post()
        self.assertEqual(bad.state, "posted")

    def test_sent_at_once(self):
        """Point of Sale posts and sends in one go. The invoice waits, the till goes on"""
        good, bad = self._invoice("btw_21", self.customer_nl), self._invoice()
        (good | bad)._post()
        self.assertFalse(bad._generate_and_send())
        self.assertFalse(bad.invoice_pdf_report_id)
        self.assertTrue(good._generate_and_send())

    def test_cron(self):
        good, bad = self._invoice("btw_21", self.customer_nl), self._invoice()
        (good | bad).auto_post = "at_date"
        # The cron commits
        (good | bad)._post()
        self.assertEqual((good.state, bad.state), ("posted", "draft"))
        self.assertEqual(bad.auto_post, "at_date", "posted once the number is there")

    def test_paid_web_order(self):
        """Confirmed and paid, the others too; the invoice waits for the number"""
        self._needs("sale", "sales_team.group_sale_manager", "base.group_system")
        self.env["ir.config_parameter"].sudo().set_param("sale.automatic_invoice", True)
        provider = self.env["payment.provider"].create(
            {
                "name": "Dummy",
                "code": "none",
                "state": "test",
                "company_id": self.company.id,
            }
        )
        method = self.env["payment.method"].create(
            {
                "name": "Dummy",
                "code": "pan_dummy",
                "provider_ids": provider.ids,
            }
        )
        journal = self.company_data["default_journal_bank"]
        way = (
            self.env["account.payment.method"]
            .sudo()
            .create({"name": "Dummy", "code": "none", "payment_type": "inbound"})
        )
        self.env["account.payment.method.line"].create(
            {
                "payment_method_id": way.id,
                "journal_id": journal.id,
                "payment_provider_id": provider.id,
            }
        )
        provider.journal_id = journal
        orders, payments = self.env["sale.order"], self.env["payment.transaction"]
        for partner, tax in (
            (self.nobody, "btw_verk_0"),
            (self.customer_nl, "btw_21"),
        ):
            product = self.env["product.product"].create(
                {"name": tax, "taxes_id": self._ref(tax).ids, "list_price": 100}
            )
            order = self.env["sale.order"].create(
                {
                    "partner_id": partner.id,
                    "order_line": [Command.create({"product_id": product.id})],
                }
            )
            order.order_line.tax_ids = self._ref(tax)
            orders |= order
            payments |= self.env["payment.transaction"].create(
                {
                    "provider_id": provider.id,
                    "payment_method_id": method.id,
                    "reference": order.name,
                    "amount": order.amount_total,
                    "currency_id": order.currency_id.id,
                    "partner_id": partner.id,
                    "sale_order_ids": order.ids,
                    "state": "done",
                }
            )
        payments._post_process()
        self.assertEqual(set(orders.mapped("state")), {"sale"})
        self.assertEqual(set(payments.mapped("is_post_processed")), {True})
        waits, posted = (order.invoice_ids for order in orders)
        self.assertEqual((waits.state, posted.state), ("draft", "posted"))
        self.assertEqual(len(self._to_do(waits)), 1)
        self.assertEqual(len(payments.payment_id), 2)
        waits.with_context(pan_without_vat=True).action_post()
        self.assertIn(waits.payment_state, ("paid", "in_payment"))
