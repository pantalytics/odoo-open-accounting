# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""One case each: what a bill asks, against what was ordered and came in."""

from odoo.exceptions import AccessError
from odoo.tests import Form, new_test_user, tagged
from odoo.tools import mute_logger

from .common import MatchCommon


@tagged("post_install", "-at_install")
class TestShouldBePaid(MatchCommon):
    # Quantities ----------------------------------------------------------------

    def test_not_received_then_in_part_then_all(self):
        line = self.order((self.goods, 10, 5)).order_line
        bill = self.bill((line, 10, 5))
        self.assertAnswer(
            bill, "no", "Bolts", "not received", "Ordered 10", "billed 10"
        )
        self.receive(line, 6)
        self.assertAnswer(bill, "exception", "received less than billed", "received 6")
        self.receive(line, 4)
        self.assertAnswer(bill, "yes")
        self.assertFalse(bill.pan_should_be_paid_reason)

    def test_one_line_in_the_other_not(self):
        order = self.order((self.goods, 10, 5), (self.nuts, 4, 2))
        self.receive(order.order_line[0], 10)
        bill = self.bill((order.order_line[0], 10, 5), (order.order_line[1], 4, 2))
        self.assertAnswer(bill, "exception", "Nuts", "not received")
        self.assertNotIn("Bolts", bill.pan_should_be_paid_reason)

    def test_more_than_ordered(self):
        line = self.order((self.goods, 10, 5)).order_line
        self.receive(line, 10)
        bill = self.bill((line, 12, 5), post=False)
        self.assertAnswer(bill, "exception", "billed more than ordered")
        bill.invoice_line_ids.quantity = 10
        self.assertAnswer(bill, "yes")
        line.product_qty = 8
        self.assertAnswer(bill, "exception", "billed more than ordered")

    def test_nothing_in_and_another_price_is_no(self):
        """Another price does not turn a No into something softer."""
        line = self.order((self.goods, 10, 5)).order_line
        bill = self.bill((line, 10, 6))
        self.assertAnswer(bill, "no", "not received", "another price")

    def test_several_bills_of_one_order(self):
        line = self.order((self.goods, 10, 5)).order_line
        self.receive(line, 6)
        second = self.bill((line, 4, 5), day="2026-06-20")
        self.assertAnswer(second, "yes")
        first = self.bill((line, 6, 5), day="2026-06-05")
        # Together they ask for 10 and there are 6: the oldest first
        self.assertAnswer(first, "yes")
        self.assertAnswer(second, "no", "on other bills and credit notes 6")
        # Once paid it has its share, whatever the date
        self.receive(line, 4)
        self.assertAnswer(second, "yes")
        third = self.bill((line, 1, 5), day="2026-06-01")
        self.assertAnswer(third, "yes")
        self.assertAnswer(second, "exception", "billed more than ordered")
        self.pay(second)
        self.assertAnswer(third, "yes")
        self.assertAnswer(first, "exception", "billed more than ordered")
        third.button_draft()
        self.assertAnswer(first, "yes")
        self.assertAnswer(third, "no")
        third.button_cancel()
        self.assertAnswer(third, False)

    def test_a_bill_twice(self):
        """The second one of the same delivery is not paid."""
        line = self.order((self.goods, 10, 5)).order_line
        self.receive(line, 10)
        bill = self.bill((line, 10, 5))
        again = self.bill((line, 10, 5), day="2026-06-11")
        self.assertAnswer(bill, "yes")
        self.assertAnswer(again, "no", "not received", "billed more than ordered")
        # The wrong one is held by hand: the right one gets the goods
        bill.pan_should_be_paid_manual = "no"
        self.assertAnswer(again, "yes")

    def test_a_bill_of_two_orders(self):
        one = self.order((self.goods, 10, 5)).order_line
        two = self.order((self.goods, 3, 5)).order_line
        self.receive(one, 10)
        bill = self.bill((one, 10, 5), (two, 3, 5))
        self.assertAnswer(bill, "exception", two.order_id.name)
        self.receive(two, 3)
        self.assertAnswer(bill, "yes")

    def test_one_order_line_on_two_bill_lines(self):
        line = self.order((self.goods, 10, 5)).order_line
        self.receive(line, 10)
        self.assertAnswer(self.bill((line, 6, 5), (line, 4, 5)), "yes")

    # Units ---------------------------------------------------------------------

    def test_other_unit_of_measure(self):
        line = self.order(
            (self.goods, 2, 60, {"product_uom_id": self.dozen.id})
        ).order_line
        self.receive(line, 2)
        unit = {"product_uom_id": self.unit.id}
        self.assertAnswer(self.bill((line, 24, 5, unit), post=False), "yes")
        self.assertAnswer(
            self.bill((line, 24, 60, unit), post=False, day="2026-06-01"),
            "exception",
            "another price",
        )

    # Prices --------------------------------------------------------------------

    def test_price_and_discount(self):
        line = self.order((self.goods, 10, 5, {"discount": 10})).order_line
        self.receive(line, 10)
        bill = self.bill((line, 10, 4.5), post=False)
        self.assertAnswer(bill, "yes")
        bill.invoice_line_ids.price_unit = 4.4
        self.assertAnswer(bill, "exception", "price 4.40 USD, ordered at 4.50 USD")
        bill.invoice_line_ids.write({"price_unit": 5, "discount": 10})
        self.assertAnswer(bill, "yes")
        line.price_unit = 6
        self.assertAnswer(bill, "exception", "another price")

    def test_tax_in_the_price(self):
        """The order has the price with tax in it, the bill without."""
        tax = self.env["account.tax"].create(
            {
                "name": "21% incl.",
                "amount": 21,
                "type_tax_use": "purchase",
                "price_include_override": "tax_included",
            }
        )
        line = self.order((self.goods, 3, 12.1, {"tax_ids": tax.ids})).order_line
        self.receive(line, 3)
        self.assertAnswer(self.bill((line, 3, 10), post=False), "yes")
        with_tax = {"tax_ids": tax.ids}
        self.assertAnswer(
            self.bill((line, 3, 12.1, with_tax), post=False, day="2026-06-02"), "yes"
        )
        self.assertAnswer(
            self.bill((line, 3, 12.1), post=False, day="2026-06-01"), "exception"
        )

    def test_tolerance(self):
        line = self.order((self.goods, 100, 10)).order_line
        self.receive(line, 100)
        bill = self.bill((line, 100, 10.2))  # 20 more, 2%
        for percent, amount, answer in (
            (0, 0, "exception"),
            (2, 0, "yes"),
            (1.9, 0, "exception"),
            (0, 20, "yes"),
            (0, 19.99, "exception"),
            (2, 19.99, "exception"),
            (1.9, 20, "exception"),
            (2, 20, "yes"),
        ):
            self.company.write(
                {
                    "pan_match_tolerance_percent": percent,
                    "pan_match_tolerance_amount": amount,
                }
            )
            self.assertAnswer(bill, answer)

    def test_tolerance_is_not_for_quantities(self):
        self.company.pan_match_tolerance_percent = 50
        line = self.order((self.goods, 100, 10)).order_line
        self.receive(line, 100)
        self.assertAnswer(self.bill((line, 101, 10)), "exception")

    # Currencies ----------------------------------------------------------------

    def test_currency_and_a_rate_that_changes(self):
        """Ordered at 8 euro. A bill in euro has nothing to do with the rate, one in
        dollars has: 10 in June, 16 in July."""
        line = self.order((self.goods, 10, 8), currency=self.eur).order_line
        self.receive(line, 10)
        for day in ("2026-06-10", "2026-07-10"):
            bill = self.bill((line, 10, 8), day=day, currency=self.eur, post=False)
            self.assertAnswer(bill, "yes")
            bill.button_cancel()
        for day, price, answer in (
            ("2026-06-10", 10, "yes"),
            ("2026-07-10", 10, "exception"),
            ("2026-07-10", 16, "yes"),
        ):
            bill = self.bill((line, 10, price), day=day, post=False)
            self.assertAnswer(bill, answer)
            bill.button_cancel()

    def test_currency_and_the_rate_on_the_bill(self):
        line = self.order((self.goods, 10, 10)).order_line
        self.receive(line, 10)
        bill = self.bill((line, 10, 7.5), currency=self.eur, post=False)
        self.assertAnswer(bill, "exception", "price 9.3750 USD, ordered at 10.00 USD")
        bill.invoice_currency_rate = 0.75
        self.assertAnswer(bill, "yes")

    def test_currency_rounds_the_price(self):
        """0.0123 dollar is 0.01 euro on the bill: that is not another price."""
        line = self.order((self.goods, 1000, 1.23), currency=self.eur).order_line
        self.receive(line, 1000)
        # 1.23 / 0.8 = 1.5375
        self.assertAnswer(self.bill((line, 1000, 1.54), post=False), "yes")
        self.assertAnswer(
            self.bill((line, 1000, 1.55), post=False, day="2026-06-01"), "exception"
        )

    def test_tolerance_amount_is_in_our_currency(self):
        self.company.pan_match_tolerance_amount = 10
        line = self.order((self.goods, 1, 800), currency=self.eur).order_line
        self.receive(line, 1)
        # 8 euro is 10 dollars
        bill = self.bill((line, 1, 808), currency=self.eur, post=False)
        self.assertAnswer(bill, "yes")
        bill.invoice_line_ids.price_unit = 808.5
        self.assertAnswer(bill, "exception")

    # What is on an order -------------------------------------------------------

    def test_without_an_order(self):
        bill = self.bill(("Rent", 1, 1000))
        self.assertAnswer(bill, False)
        self.assertFalse(bill.pan_should_be_paid_reason)

    def test_freight(self):
        order = self.order((self.goods, 10, 5), (self.freight, 1, 25))
        goods, freight = order.order_line
        bill = self.bill((goods, 10, 5), (freight, 1, 25))
        # Freight never comes in: with none of the goods here it is a plain No
        self.assertAnswer(bill, "no")
        self.receive(goods, 10)
        self.assertAnswer(bill, "yes")
        bill.button_draft()
        loose = self.bill((goods, 10, 5), ("Fuel surcharge", 1, 3))
        self.assertAnswer(loose, "exception", "Fuel surcharge: not on a purchase order")

    def test_services(self):
        order = self.order((self.hours, 10, 80), (self.freight, 1, 25))
        hours, freight = order.order_line
        self.assertAnswer(self.bill((freight, 1, 25)), "yes")
        bill = self.bill((hours, 10, 80))
        self.assertAnswer(bill, "no")
        hours.qty_received = 10
        self.assertAnswer(bill, "yes")
        hours.qty_received = 8
        self.assertAnswer(bill, "exception")
        # Billed on ordered quantities: nobody types what came in
        self.hours.purchase_method = "purchase"
        self.assertAnswer(bill, "yes")

    def test_free_sample(self):
        order = self.order((self.goods, 10, 5), (self.nuts, 2, 0))
        goods, sample = order.order_line
        self.receive(goods, 10)
        bill = self.bill((goods, 10, 5), (goods, 1, 0), (sample, 2, 0), ("Gift", 1, 0))
        self.assertAnswer(bill, "yes")
        charged = self.bill((sample, 2, 3), post=False)
        self.assertAnswer(charged, "no", "another price")

    def test_another_product(self):
        line = self.order((self.goods, 10, 5)).order_line
        self.receive(line, 10)
        bill = self.bill((line, 10, 5, {"product_id": self.nuts.id}))
        self.assertAnswer(bill, "exception", "another product")

    def test_order_not_confirmed(self):
        order = self.order((self.goods, 10, 5), (self.freight, 1, 9), confirm=False)
        goods, freight = order.order_line
        bill = self.bill((goods, 10, 5), post=False)
        self.assertAnswer(bill, "no", "the order is not confirmed")
        self.assertAnswer(self.bill((freight, 1, 9), post=False), "exception")
        order.button_confirm()
        self.receive(goods, 10)
        self.assertAnswer(bill, "yes")

    def test_order_line_deleted(self):
        order = self.order((self.goods, 10, 5), (self.freight, 1, 9), confirm=False)
        goods, freight = order.order_line
        bill = self.bill((goods, 10, 5), (freight, 1, 9), post=False)
        self.assertAnswer(bill, "no")
        goods.unlink()
        self.assertAnswer(bill, "exception", "not on a purchase order")
        order.button_cancel()
        order.unlink()
        self.assertAnswer(bill, False)

    # Down payments -------------------------------------------------------------

    def advance(self, order, amount, **vals):
        """A bill of the vendor, put on the order as Purchase Matching does it"""
        bill = self.bill(("Advance", 1, amount), day="2026-06-02", **vals)
        self.assertAnswer(bill, False)
        self.env["bill.to.po.wizard"].with_context(
            active_ids=[-line.id for line in bill.invoice_line_ids]
        ).create(
            {"purchase_order_id": order.id, "partner_id": self.partner_a.id}
        ).action_add_downpayment()
        return bill

    def test_down_payment(self):
        order = self.order((self.goods, 10, 100))
        goods = order.order_line
        advance = self.advance(order, 300)
        self.assertAnswer(advance, "yes")
        self.pay(advance)
        self.assertAnswer(advance, "no", "a payment is on its way")
        self.receive(goods, 10)
        order.action_create_invoice()
        bill = order.invoice_ids - advance
        bill.invoice_date = "2026-06-20"
        self.assertEqual(bill.amount_untaxed, 700)
        self.assertAnswer(bill, "yes")
        # The vendor did not take it off
        bill.invoice_line_ids.filtered("is_downpayment").unlink()
        self.assertEqual(bill.amount_untaxed, 1000)
        self.assertAnswer(bill, "exception", "300.00", "with the down payment")

    def test_down_payment_too_much_or_twice(self):
        order = self.order((self.goods, 10, 100))
        self.assertAnswer(self.advance(order, 1200), "exception", "200.00")
        order = self.order((self.goods, 10, 100))
        advance = self.advance(order, 300)
        line = order.order_line.filtered(
            lambda ln: ln.is_downpayment and not ln.display_type
        )
        again = self.bill((line, 1, 300))
        self.assertAnswer(advance, "yes")
        self.assertAnswer(again, "exception", "was billed before")

    def test_down_payment_in_another_currency(self):
        order = self.order((self.goods, 10, 100))
        self.assertAnswer(self.advance(order, 123.45, currency=self.eur), "yes")

    # Credit notes --------------------------------------------------------------

    def refund(self, bill, quantity=None, price=None, post=True):
        refund = bill._reverse_moves([{"invoice_date": "2026-06-15"}])
        line = refund.invoice_line_ids[:1]
        self.assertTrue(line.purchase_line_id)
        if quantity is not None:
            line.quantity = quantity
        if price is not None:
            line.price_unit = price
        if post:
            refund.action_post()
        return refund

    def test_credit_note_for_what_did_not_come(self):
        line = self.order((self.goods, 10, 5)).order_line
        self.receive(line, 6)
        bill = self.bill((line, 10, 5))
        self.assertAnswer(bill, "exception")
        refund = self.refund(bill, quantity=4, post=False)
        self.assertAnswer(bill, "exception")  # a draft promises nothing
        refund.action_post()
        self.assertAnswer(bill, "yes")
        self.assertAnswer(refund, False)
        refund.button_draft()
        self.assertAnswer(bill, "exception")

    def test_credit_note_for_the_price(self):
        line = self.order((self.goods, 10, 5)).order_line
        self.receive(line, 10)
        bill = self.bill((line, 10, 6))
        self.assertAnswer(bill, "exception", "another price")
        self.refund(bill, quantity=10, price=1)
        self.assertAnswer(bill, "yes")
        # Nothing went back, so there is nothing for another bill
        self.assertAnswer(self.bill((line, 10, 5), day="2026-06-20"), "no")

    def test_credit_note_for_all_and_a_new_bill(self):
        line = self.order((self.goods, 10, 5)).order_line
        self.receive(line, 10)
        bill = self.bill((line, 10, 7))
        self.refund(bill)
        self.assertAnswer(self.bill((line, 10, 5), day="2026-06-20"), "yes")

    # By hand -------------------------------------------------------------------

    def test_by_hand_and_back(self):
        self.env = self.env(context={})
        line = self.order((self.goods, 10, 5)).order_line
        bill = self.bill((line, 10, 5))
        user = new_test_user(
            self.env, "invoicing", groups="account.group_account_invoice"
        )
        self.cr.precommit.run()  # what is made in one transaction is not tracked
        mine = bill.with_user(user)
        mine.pan_should_be_paid_manual = "yes"
        self.cr.precommit.run()
        self.env.invalidate_all()
        self.assertAnswer(bill, "yes", "not received")
        self.assertEqual(bill.pan_should_be_paid_user_id, user)
        self.assertTrue(bill.pan_should_be_paid_date)
        said = bill.message_ids.sudo().tracking_value_ids.filtered(
            lambda value: value.field_id.name == "pan_should_be_paid_manual"
        )
        self.assertEqual(said.new_value_char, "Yes")
        self.assertEqual(said.mail_message_id.author_id, user.partner_id)
        # It stays, whatever comes in or goes back
        self.receive(line, 6)
        self.assertAnswer(bill, "yes")
        # Somebody else who saves the same says nothing new
        bill.write({"pan_should_be_paid_manual": "yes"})
        self.assertEqual(bill.pan_should_be_paid_user_id, user)
        mine.pan_should_be_paid_manual = False
        self.assertAnswer(bill, "exception")
        self.assertFalse(bill.pan_should_be_paid_user_id)
        self.assertFalse(bill.pan_should_be_paid_date)

    def test_by_hand_in_a_locked_period(self):
        line = self.order((self.goods, 10, 5)).order_line
        self.company_data["default_journal_purchase"].restrict_mode_hash_table = True
        bill = self.bill((line, 10, 5))
        self.assertTrue(bill.inalterable_hash)
        self.company.write(
            {
                name: "2026-06-30"
                for name in (
                    "fiscalyear_lock_date",
                    "tax_lock_date",
                    "purchase_lock_date",
                    "hard_lock_date",
                )
            }
        )
        user = new_test_user(self.env, "books", groups="account.group_account_user")
        bill.with_user(user).pan_should_be_paid_manual = "exception"
        self.assertAnswer(bill, "exception")
        bill.with_user(user).pan_should_be_paid_manual = False
        self.receive(line, 10)
        self.env.flush_all()
        self.assertAnswer(bill, "yes")

    def test_who_said_it_is_not_a_default(self):
        other = self.env.ref("base.user_admin")
        self.env = self.env(context={"default_pan_should_be_paid_user_id": other.id})
        self.assertFalse(self.bill(("Rent", 1, 1000)).pan_should_be_paid_user_id)
        self.env = self.env(context={"default_pan_should_be_paid_manual": "yes"})
        bill = self.bill(("Rent", 1, 1000))
        self.assertEqual(bill.pan_should_be_paid_user_id, self.env.user)

    def test_by_hand_without_an_order(self):
        bill = self.bill(("Rent", 1, 1000))
        bill.pan_should_be_paid_manual = "no"
        self.assertAnswer(bill, "no")

    def test_copy_and_reversal_start_anew(self):
        line = self.order((self.goods, 10, 5)).order_line
        bill = self.bill((line, 10, 5))
        bill.pan_should_be_paid_manual = "yes"
        for other in (bill.copy(), bill._reverse_moves()):
            self.assertFalse(other.pan_should_be_paid_manual)
            self.assertFalse(other.pan_should_be_paid_user_id)
            self.assertAnswer(other, False)

    # Rights --------------------------------------------------------------------

    @mute_logger("odoo.addons.base.models.ir_model")
    def test_rights(self):
        line = self.order((self.goods, 10, 5)).order_line
        bill = self.bill((line, 10, 5))
        buyer = new_test_user(self.env, "buyer", groups="purchase.group_purchase_user")
        auditor = new_test_user(
            self.env, "auditor", groups="account.group_account_readonly"
        )
        for user in (buyer, auditor):
            seen = bill.with_user(user)
            self.assertAnswer(seen, "no", "not received")
            with self.assertRaises(AccessError):
                seen.write({"pan_should_be_paid_manual": "yes"})
        with self.assertRaises(AccessError):
            self.bill((line, 1, 5), post=False).with_user(buyer).copy(
                {"pan_should_be_paid_manual": "yes"}
            )
        # Nobody signs for somebody else
        clerk = new_test_user(self.env, "clerk", groups="account.group_account_invoice")
        bill.with_user(clerk).write(
            {
                "pan_should_be_paid_manual": "yes",
                "pan_should_be_paid_user_id": buyer.id,
                "pan_should_be_paid_date": "2020-01-01",
            }
        )
        self.assertEqual(bill.pan_should_be_paid_user_id, clerk)
        self.assertGreater(bill.pan_should_be_paid_date.year, 2020)
        bill.with_user(clerk).write({"pan_should_be_paid_user_id": buyer.id})
        self.assertEqual(bill.pan_should_be_paid_user_id, clerk)
        # The buyer types what came in, and the bill follows
        bill.pan_should_be_paid_manual = False
        service = self.order((self.hours, 3, 5)).order_line
        other = self.bill((service, 3, 5))
        self.assertAnswer(other, "no")
        service.with_user(buyer).qty_received = 3
        self.env.flush_all()
        self.assertAnswer(other, "yes")

    # Setting -------------------------------------------------------------------

    def test_setting_per_company(self):
        line = self.order((self.goods, 10, 5)).order_line
        bill, paid = self.bill((line, 10, 5)), self.bill((line, 1, 5))
        other = self.setup_other_company(name="Other")["company"]
        there = self.order((self.hours, 1, 5), company=other).order_line
        abroad = self.bill((there, 1, 5), company=other)
        self.assertAnswer(bill, "no")
        self.assertAnswer(abroad, False)
        self.company.pan_three_way_match = False
        self.assertAnswer(bill, False)
        self.assertFalse(bill._pan_held())
        self.pay(paid)
        other.pan_three_way_match = True
        self.assertAnswer(abroad, "no")
        self.assertAnswer(bill, False)
        # What was paid before is left alone
        self.company.pan_three_way_match = True
        self.assertAnswer(bill, "no")
        self.assertAnswer(paid, False)

    def test_a_branch_has_its_own_setting(self):
        branch = self.env["res.company"].create(
            {"name": "Branch", "parent_id": self.company.id}
        )
        self.env.user.company_ids += branch
        self.partner_a.with_company(
            branch
        ).property_account_payable_id = self.company_data["default_account_payable"]
        line = self.order((self.hours, 1, 5), company=branch).order_line
        bill = self.bill((line, 1, 5), company=branch)
        self.assertAnswer(bill, False)
        branch.pan_three_way_match = True
        self.assertAnswer(bill, "no")
        # An order of the head office, billed to the branch
        line = self.order((self.hours, 2, 5)).order_line
        line.qty_received = 2
        self.assertAnswer(self.bill((line, 2, 5), company=branch), "yes")

    def test_setting_on_the_screen(self):
        settings = self.env["res.config.settings"].create({})
        self.assertTrue(settings.pan_three_way_match)
        settings.write({"pan_match_tolerance_percent": 2, "pan_three_way_match": False})
        settings.execute()
        self.assertFalse(self.company.pan_three_way_match)
        self.assertEqual(self.company.pan_match_tolerance_percent, 2)

    # Screen --------------------------------------------------------------------

    def test_form_of_a_draft(self):
        """The answer follows what is typed, before it is saved, and saving does not make
        it one that was set by hand."""
        line = self.order((self.goods, 10, 5)).order_line
        self.receive(line, 10)
        bill = self.bill((line, 10, 5), post=False)
        with Form(bill) as form:
            self.assertEqual(form.pan_should_be_paid, "yes")
            with form.invoice_line_ids.edit(0) as item:
                item.quantity = 11
            self.assertEqual(form.pan_should_be_paid, "exception")
            self.assertIn("billed 11", form.pan_should_be_paid_reason)
            with form.invoice_line_ids.edit(0) as item:
                item.quantity = 12
            self.assertIn("billed 12", form.pan_should_be_paid_reason)
        self.assertAnswer(bill, "exception", "billed 12")
        self.assertFalse(bill.pan_should_be_paid_manual)

    def test_bill_made_from_the_order(self):
        order = self.order((self.goods, 10, 5), (self.freight, 1, 9))
        self.receive(order.order_line[0], 4)
        order.action_create_invoice()
        self.assertEqual(order.invoice_ids.amount_untaxed, 29)
        self.assertAnswer(order.invoice_ids, "yes")

    def test_matched_with_the_order_later(self):
        line = self.order((self.goods, 10, 5)).order_line
        bill = self.bill(("Bolts", 10, 5, {"product_id": self.goods.id}), post=False)
        self.assertAnswer(bill, False)
        bill.invoice_line_ids.purchase_line_id = line
        self.assertAnswer(bill, "no")
        bill.invoice_line_ids.purchase_line_id = False
        self.assertAnswer(bill, False)

    def test_list_filter(self):
        line = self.order((self.goods, 10, 5)).order_line
        bill = self.bill((line, 10, 5))
        view = self.env.ref("account.view_account_bill_filter")
        arch = self.env["account.move"].get_view(view.id, "search")["arch"]
        self.assertIn("pan_should_be_paid_no", arch)
        self.assertIn(
            bill, self.env["account.move"].search([("pan_should_be_paid", "=", "no")])
        )
        self.assertEqual(
            self.env["account.move"].search_count(
                [("id", "=", bill.id), ("pan_should_be_paid", "!=", "no")]
            ),
            0,
        )
