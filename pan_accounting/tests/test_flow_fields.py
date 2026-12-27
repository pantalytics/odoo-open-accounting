# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""A user cannot give a record a link that a button owns: not with a value, not with a
default of the call, and not with an own default. For every model of the database."""

import json

from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import Form, new_test_user, tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

ONLY_BUTTONS = "with the buttons only"
SOMETHING = {
    "boolean": True,
    "many2one": 1,
    "one2many": [Command.link(1)],
    "many2many": [Command.link(1)],
    "json": {"a": 1},
}


@tagged("post_install", "-at_install")
class TestFlowFields(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.user = new_test_user(
            cls.env,
            "flow_fields",
            "account.group_account_manager,account.group_account_user",
            company_id=cls.company_data["company"].id,
            company_ids=[Command.set(cls.company_data["company"].ids)],
        )

    def owned(self):
        for model in self.env.values():
            if hasattr(model, "_pan_flow_fields") and not model._abstract:
                for name in sorted(model._pan_flow_fields()):
                    field = model._fields[name]
                    if field.store or field.type == "one2many":
                        yield model.with_user(self.user), field

    def something(self, field):
        if field.type == "selection":
            return field.get_values(self.env)[-1]
        return SOMETHING.get(field.type, "x")

    def own_default(self, field, value):
        """As any user may write it"""
        field_id = self.env["ir.model.fields"]._get(field.model_name, field.name).id
        return (
            self.env["ir.default"]
            .with_user(self.user)
            .create(
                {
                    "field_id": field_id,
                    "user_id": self.user.id,
                    "json_value": json.dumps(value),
                }
            )
        )

    def test_every_field(self):
        seen = set()
        for model, field in self.owned():
            value = self.something(field)
            seen.add(str(field))
            with self.subTest(field=str(field)):
                with self.assertRaisesRegex(UserError, ONLY_BUTTONS):
                    model.create({field.name: value})
                calls = model.with_context(**{f"default_{field.name}": value})
                with self.assertRaisesRegex(UserError, ONLY_BUTTONS):
                    calls.create({})
                default = self.own_default(field, value)
                with self.assertRaisesRegex(UserError, ONLY_BUTTONS):
                    model.create({})
                default.unlink()
                with self.assertRaisesRegex(UserError, ONLY_BUTTONS):
                    model.browse().write({field.name: value})
                self.assertFalse(field.copy, "a copy is not of the flow")
        self.assertIn("account.move.line.pan_no_cash", seen)

    def entry(self, **vals):
        account = self.company_data["default_account_expense"]
        return {
            "move_type": "entry",
            "line_ids": [
                Command.create({"account_id": account.id, "balance": amount, **vals})
                for amount in (5, -5)
            ],
        }

    def test_within_another_record(self):
        Move = self.env["account.move"].with_user(self.user)
        with self.assertRaisesRegex(UserError, ONLY_BUTTONS):
            Move.create(self.entry(pan_no_cash=True))
        move = Move.with_context(default_pan_no_cash=True).create(self.entry())
        self.assertFalse(any(move.line_ids.mapped("pan_no_cash")))
        with self.assertRaisesRegex(UserError, ONLY_BUTTONS):
            move.write(
                {"line_ids": [Command.update(move.line_ids[0].id, {"pan_no_cash": 1})]}
            )

    def test_a_button_does_not_take_the_default_of_a_user(self):
        """It makes its entries with sudo, and that still reads what the user keeps"""
        self.own_default(self.env["account.move.line"]._fields["pan_no_cash"], True)
        Move = self.env["account.move"].with_user(self.user).sudo()
        self.assertFalse(any(Move.create(self.entry()).line_ids.mapped("pan_no_cash")))
        called = Move.with_context(default_pan_no_cash=True)
        self.assertFalse(
            any(called.create(self.entry()).line_ids.mapped("pan_no_cash"))
        )
        given = Move.create(self.entry(pan_no_cash=True))
        self.assertTrue(all(given.line_ids.mapped("pan_no_cash")))

    def test_what_a_user_does_every_day(self):
        seller = new_test_user(self.env, "flow_seller", "account.group_account_invoice")
        Move = self.env["account.move"].with_user(seller)
        with Form(Move.with_context(default_move_type="out_invoice")) as form:
            form.partner_id = self.partner_a
            with form.invoice_line_ids.new() as line:
                line.product_id = self.product_a
        invoice = form.save()
        invoice.action_post()
        copy = invoice.copy()
        copy.auto_post = "monthly"
        copy.invoice_date = "2025-01-31"
        copy.action_post()
        self.assertTrue(
            Move.search([("auto_post_origin_id", "=", copy.id), ("id", "!=", copy.id)])
        )
        wizard = (
            self.env["account.move.reversal"]
            .with_user(seller)
            .with_context(active_model="account.move", active_ids=invoice.ids)
            .create({"journal_id": invoice.journal_id.id})
        )
        wizard.refund_moves()
        self.assertEqual(invoice.reversal_move_ids.state, "draft")
        self.assertEqual(invoice.create_uid, seller)

    def test_import(self):
        """A file may have the columns, as long as they are empty"""
        account = self.company_data["default_account_expense"]
        names = ["ref", "line_ids/account_id/.id", "line_ids/debit", "line_ids/credit"]
        rows = [["Import", account.id, "5", "0"], ["", account.id, "0", "5"]]
        Move = self.env["account.move"].with_user(self.user)
        for extra, allowed in (([], True), ([""], True), (["1"], False)):
            result = Move.load(
                names + ["line_ids/pan_no_cash"] * len(extra),
                [row + extra for row in rows],
            )
            self.assertEqual(bool(result["ids"]), allowed, result["messages"])

    def test_take_back_leaves_what_is_not_an_entry(self):
        """Links from before this check"""
        invoice = self.init_invoice("out_invoice", amounts=[100], post=True)
        entry = self.env["account.move"].create(self.entry())
        entry.action_post()
        other = self.setup_other_company()["company"]
        entry._pan_take_back(other)
        self.assertEqual(entry.state, "posted")
        self.assertFalse(entry.reversal_move_ids)
        # An invoice that says it reverses the entry, does not
        refund = self.init_invoice("out_refund", amounts=[5], post=True)
        refund.reversed_entry_id = entry
        invoice._pan_take_back()
        self.assertEqual(invoice.state, "posted")
        self.assertFalse(invoice.reversal_move_ids)
        entry._pan_take_back(entry.company_id)
        self.assertEqual(refund.state, "posted")
        self.assertFalse(entry.exists().filtered(lambda move: move.state == "posted"))
