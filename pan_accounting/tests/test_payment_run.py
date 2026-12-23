# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""Random payment runs: the file for the bank, the ledger and the statement agree."""

import base64
import random
from collections import defaultdict
from datetime import timedelta

from lxml import etree

from odoo import Command, fields
from odoo.exceptions import UserError
from odoo.tests import tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

NAMES = [
    "Zoë & Söhne <GmbH>",
    "شركة الاختبار",
    "🚜 Tractors",
    'O\'Brien "Quoted"',
    "N" * 300,
]
IBANS = [
    "NL20INGB0001234567",
    "DE89370400440532013000",
    "BE68539007547034",
    "FR1420041010050500013M02606",
    "NL39RABO0300065264",
]


@tagged("post_install", "-at_install")
class TestPaymentRun(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        eur = cls.env.ref("base.EUR")
        eur.active = True
        cls.company.currency_id = eur
        cls.bank = cls.company_data["default_journal_bank"]
        Bank = cls.env["res.partner.bank"]
        cls.bank.bank_account_id = Bank.create(
            {
                "acc_number": "NL91ABNA0417164300",
                "partner_id": cls.company.partner_id.id,
                "allow_out_payment": True,
            }
        )
        cls.vendors = cls.env["res.partner"].create([{"name": name} for name in NAMES])
        for vendor, iban in zip(cls.vendors, IBANS, strict=True):
            Bank.create(
                {
                    "acc_number": iban,
                    "partner_id": vendor.id,
                    "allow_out_payment": True,
                }
            )
        cls.today = fields.Date.context_today(cls.company)

    def book(self, vendor, amount, move_type="in_invoice", days=0, ref="BILL"):
        due = self.today + timedelta(days=days)
        move = self.env["account.move"].create(
            {
                "move_type": move_type,
                "partner_id": vendor.id,
                "invoice_date": self.today,
                "invoice_payment_term_id": False,
                "invoice_date_due": due,
                "ref": ref,
                "partner_bank_id": vendor.bank_ids.id,
                "invoice_line_ids": [
                    Command.create({"name": "A", "price_unit": amount, "tax_ids": []})
                ],
            }
        )
        move.action_post()
        return move

    def run_order(self, bills):
        # The planner knows nothing of what is new in a transaction
        self.env.flush_all()
        self.env.cr.execute("ANALYZE account_move, account_move_line, account_payment")
        order = self.env["account.payment.order"].browse(
            bills.create_account_payment_line()["res_id"]
        )
        order.draft2open()
        order.open2generated()
        xml = etree.fromstring(base64.b64decode(order.payment_file_id.datas))
        paid = defaultdict(float)
        for node in xml.iterfind(".//{*}CdtTrfTxInf"):
            paid[node.findtext(".//{*}CdtrAcct//{*}IBAN")] += float(
                node.findtext(".//{*}InstdAmt")
            )
        self.assertAlmostEqual(
            sum(paid.values()), float(xml.findtext(".//{*}GrpHdr/{*}CtrlSum")), 2
        )
        return order, xml, paid

    def test_random_runs(self):
        for seed in range(6):
            rnd = random.Random(seed)
            bills = self.env["account.move"]
            owed = defaultdict(float)
            for number in range(rnd.randint(1, 25)):
                vendor = rnd.choice(self.vendors)
                amount = rnd.choice([0.01, 0.1, 33.33, round(rnd.uniform(1, 9999), 2)])
                bills |= self.book(
                    vendor, amount, days=rnd.randint(-9, 9), ref=f"R{seed}/{number}"
                )
                owed[vendor.bank_ids.sanitized_acc_number] += amount
            order, _xml, paid = self.run_order(bills)
            self.assertEqual(set(paid), set(owed), seed)
            for iban, amount in owed.items():
                self.assertAlmostEqual(paid[iban], amount, 2, f"{seed} {iban}")
            order.generated2uploaded()
            self.assertLessEqual(
                set(bills.mapped("payment_state")), {"in_payment", "paid"}
            )
            with self.assertRaises(UserError), self.cr.savepoint():
                bills[:1].create_account_payment_line()

    def test_credit_note_in_the_run(self):
        """The vendor gets what is left, and never a negative amount"""
        vendor = self.vendors[0]
        bill = self.book(vendor, 100, ref="B1")
        refund = self.book(vendor, 30, "in_refund", ref="C1")
        order, _xml, paid = self.run_order(bill | refund)
        self.assertEqual(list(paid.values()), [70.0])
        order.generated2uploaded()
        self.assertLessEqual(
            set((bill | refund).mapped("payment_state")), {"in_payment", "paid"}
        )

    def test_only_a_credit_note(self):
        refund = self.book(self.vendors[0], 30, "in_refund", ref="C2")
        with self.assertRaises(UserError):
            self.run_order(refund)

    def test_an_account_nobody_trusts(self):
        vendor = self.vendors[1]
        bill = self.book(vendor, 100, ref="B2")
        vendor.bank_ids.allow_out_payment = False
        with self.assertRaises(UserError):
            self.run_order(bill)

    def test_undo_a_run(self):
        """Cancel after the file was made: the bill can be paid again, once"""
        bill = self.book(self.vendors[2], 100, ref="B3")
        order, _xml, _paid = self.run_order(bill)
        order.action_cancel()
        self.assertEqual(bill.amount_residual, 100)
        _order, _xml, paid = self.run_order(bill)
        self.assertEqual(list(paid.values()), [100.0])
