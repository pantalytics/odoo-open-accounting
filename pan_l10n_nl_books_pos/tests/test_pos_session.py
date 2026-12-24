# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""NL-VAT-15 and 23 in the shop: the invoice waits for the VAT number, the register does
not."""

from uuid import uuid4

from odoo import Command, fields
from odoo.exceptions import UserError
from odoo.tests import tagged

from odoo.addons.pan_l10n_nl_books.tests.test_tax_rules import TaxRulesCommon


@tagged("post_install", "-at_install")
class TestPosSession(TaxRulesCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.user.group_ids |= cls.env.ref("point_of_sale.group_pos_manager")
        cls.env.user.group_ids |= cls.env.ref("base.group_system")
        cls.nobody = cls.env["res.partner"].create(
            {
                "name": "Dupont & Fils",
                "country_id": cls.env.ref("base.be").id,
                "is_company": True,
            }
        )
        cls.goods = cls.env["product.product"].create(
            {
                "name": "Mug",
                "available_in_pos": True,
                "lst_price": 100.0,
                "taxes_id": [
                    Command.set(cls.template.ref("btw_X0_producten").ids),
                ],
            }
        )
        Journal, Method = cls.env["account.journal"], cls.env["pos.payment.method"]
        till = Journal.create({"name": "Till", "type": "cash", "code": "TILL"})
        cls.cash = Method.create({"name": "Cash", "journal_id": till.id})
        cls.bank = Method.create(
            {"name": "Card", "journal_id": cls.company_data["default_journal_bank"].id}
        )
        cls.config = cls.env["pos.config"].create(
            {
                "name": "Shop",
                "payment_method_ids": [Command.set((cls.cash | cls.bank).ids)],
            }
        )
        cls.config.open_ui()
        cls.session = cls.config.current_session_id
        cls.session.set_opening_control(0, "")

    def _sell(self, pays, partner=None, invoice=True, refund_of=None):
        total = sum(pays.values())
        qty = -1 if refund_of else 1
        line = {
            "product_id": self.goods.id,
            "qty": qty,
            "price_unit": 100.0,
            "price_subtotal": total,
            "price_subtotal_incl": total,
            "tax_ids": [Command.set(self.goods.taxes_id.ids)],
            "refunded_orderline_id": refund_of.lines.id if refund_of else False,
        }
        uuid = str(uuid4())
        self.env["pos.order"].sync_from_ui(
            [
                {
                    "uuid": uuid,
                    "session_id": self.session.id,
                    "partner_id": (partner or self.nobody).id,
                    "amount_tax": 0,
                    "amount_total": total,
                    "amount_paid": total,
                    "amount_return": 0,
                    "to_invoice": invoice,
                    "is_refund": bool(refund_of),
                    "state": "paid",
                    "company_id": self.company.id,
                    "date_order": fields.Datetime.to_string(fields.Datetime.now()),
                    "lines": [Command.create(line)],
                    "payment_ids": [
                        Command.create({"payment_method_id": way.id, "amount": amount})
                        for way, amount in pays.items()
                    ],
                }
            ]
        )
        return self.env["pos.order"].search([("uuid", "=", uuid)])

    def _close(self):
        self.session.invalidate_recordset()
        cash = self.session.cash_register_balance_end
        self.session.post_closing_cash_details(cash)
        # Two requests, so the difference is read again
        self.session.invalidate_recordset()
        self.assertTrue(self.session.close_session_from_ui()["successful"])
        self.assertEqual(self.session.state, "closed")

    def _balances(self):
        """Of all that is posted, with nothing open on the customer or the till"""
        lines = self.env["account.move.line"].search(
            [("company_id", "=", self.company.id), ("parent_state", "=", "posted")]
        )
        open_items = lines.filtered(
            lambda ln: ln.account_type == "asset_receivable" and not ln.reconciled
        )
        self.assertFalse(open_items)
        self.assertAlmostEqual(sum(lines.mapped("balance")), 0.0)
        return {
            kind: sum(
                lines.filtered(lambda ln, k=kind: ln.account_type == k).mapped(
                    "balance"
                )
            )
            for kind in ("income", "income_other", "expense")
        }

    def _to_do(self, invoice):
        return invoice.activity_ids.filtered(
            lambda a: a.summary == "VAT number missing"
        )

    def test_close_and_post_later(self):
        """Paid with cash and card, beside an order without an invoice"""
        order = self._sell({self.cash: 60.0, self.bank: 40.0})
        self._sell({self.cash: 100.0}, invoice=False)
        invoice = order.account_move
        self.assertEqual(invoice.state, "draft")
        self._close()
        self.assertEqual(invoice.state, "draft")
        self.assertEqual(len(self._to_do(invoice)), 1)
        entry = self.session.move_id
        self.assertEqual(entry.state, "posted")
        income = entry.line_ids.filtered(lambda ln: ln.account_type == "income")
        self.assertAlmostEqual(sum(income.mapped("balance")), -100.0)
        self.nobody.vat = "BE0477472701"
        invoice.action_post()
        self.assertIn(invoice.payment_state, ("paid", "in_payment"))
        self.assertAlmostEqual(invoice.amount_residual, 0.0)
        self.assertEqual(
            self._balances(),
            {"income": -200.0, "income_other": 0.0, "expense": 0.0},
        )

    def test_refund_of_that_order(self):
        order = self._sell({self.cash: 60.0, self.bank: 40.0})
        refund = self._sell({self.cash: -100.0}, refund_of=order)
        self.assertEqual(refund.account_move.move_type, "out_refund")
        self._close()
        self.nobody.vat = "BE0477472701"
        order.account_move.action_post()
        self.assertEqual(refund.account_move.state, "posted")
        self.assertEqual(
            self._balances(), {"income": 0.0, "income_other": 0.0, "expense": 0.0}
        )

    def test_number_filled_in_before_closing(self):
        """The cashier asks the customer, and cannot post the invoice"""
        invoice = self._sell({self.cash: 100.0}).account_move
        self.nobody.vat = "BE0477472701"
        self._close()
        self.assertEqual(invoice.state, "draft")

    def test_other_drafts_stop_it(self):
        """Alone, and beside one that waits"""
        other = self._sell({self.cash: 100.0}, partner=self.customer_be).account_move
        self.assertEqual(other.state, "posted")
        # Odoo does not reset it while the session is open
        other.state = "draft"
        for _again in range(2):
            with self.assertRaisesRegex(UserError, "not posted"), self.cr.savepoint():
                self._close()
            self._sell({self.cash: 100.0})
        other.state = "posted"
        self._close()
