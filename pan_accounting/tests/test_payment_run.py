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
from odoo.tests import new_test_user, tagged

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

    def book(
        self, vendor, amount, move_type="in_invoice", days=0, ref="BILL", bank=None
    ):
        due = self.today + timedelta(days=days)
        move = self.env["account.move"].create(
            {
                "move_type": move_type,
                "partner_id": vendor.id,
                "invoice_date": self.today,
                "invoice_payment_term_id": False,
                "invoice_date_due": due,
                "ref": ref,
                "partner_bank_id": (bank or vendor.bank_ids).id,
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

    def second_account(self, vendor):
        return self.env["res.partner.bank"].create(
            {
                "acc_number": "NL02ABNA0123456789",
                "partner_id": vendor.id,
                "allow_out_payment": True,
                "sequence": 99,
            }
        )

    def test_nothing_found_is_said(self):
        """A bill without a method, and the wizard looks for one with this method"""
        bill = self.book(self.vendors[0], 100)
        bill.preferred_payment_method_line_id = False
        order = self.env["account.payment.order"].create(
            {
                "payment_type": "outbound",
                "payment_method_line_id": self.bank.outbound_payment_method_line_ids[
                    :1
                ].id,
            }
        )
        wizard = (
            self.env["account.payment.line.create"]
            .with_context(active_model=order._name, active_id=order.id)
            .create(
                {"date_type": "due", "due_date": self.today, "target_move": "posted"}
            )
        )
        wizard.payment_mode = "same"
        with self.assertRaisesRegex(UserError, "Same or Empty"):
            wizard.populate()
        wizard.payment_mode = "same_or_null"
        wizard.populate()
        self.assertIn(bill, wizard.move_line_ids.move_id)
        wizard.partner_ids = self.vendors[1]
        with self.assertRaisesRegex(UserError, "Nothing found"):
            wizard.populate()

    def test_the_account_on_the_bill(self):
        """A vendor with two accounts: each bill is paid to its own"""
        vendor = self.vendors[0]
        first = vendor.bank_ids
        second = self.second_account(vendor)
        self.assertEqual(vendor.bank_ids[0], first)
        bills = self.env["account.move"]
        for bank, amount in ((second, 60.0), (first, 40.0), (second, 5.0)):
            bills |= self.book(vendor, amount, ref=f"T{amount}", bank=bank)
        _order, _xml, paid = self.run_order(bills)
        self.assertEqual(
            paid,
            {first.sanitized_acc_number: 40.0, second.sanitized_acc_number: 65.0},
        )
        self.assertEqual(bills.mapped("partner_bank_id"), second | first)
        self.assertEqual(bills[0].partner_bank_id, second)

    def test_the_text_for_the_vendor(self):
        """The vendor's number. Without one it is ours, with a day anybody can read."""
        vendor = self.vendors[0]
        with_ref = self.book(vendor, 100.0, ref="F-778")
        without = self.book(self.vendors[1], 50.0, ref=False)
        self.pay_part(with_ref, 30.0)
        _order, xml, paid = self.run_order(with_ref | without)
        self.assertEqual(sorted(paid.values()), [50.0, 70.0])
        texts = [node.text for node in xml.iterfind(".//{*}RmtInf/{*}Ustrd")]
        self.assertEqual(texts[0], "F-778")
        self.assertEqual(texts[1], f"{without.name} {without.invoice_date.isoformat()}")

    def pay_part(self, bill, amount):
        """A correction by hand, matched with the bill"""
        item = bill.line_ids.filtered(lambda ln: ln.display_type == "payment_term")
        entry = self.env["account.move"].create(
            {
                "date": self.today,
                "line_ids": [
                    Command.create(
                        {
                            "account_id": item.account_id.id,
                            "partner_id": bill.partner_id.id,
                            "balance": amount,
                        }
                    ),
                    Command.create(
                        {
                            "account_id": self.company_data[
                                "default_account_expense"
                            ].id,
                            "balance": -amount,
                        }
                    ),
                ],
            }
        )
        entry.action_post()
        (item | entry.line_ids[0]).reconcile()

    def test_an_account_that_may_not_be_paid_any_more(self):
        """Archived or not trusted after the order was confirmed"""
        for number, vals in enumerate(
            ({"active": False}, {"allow_out_payment": False})
        ):
            vendor = self.vendors[number + 1]
            bill = self.book(vendor, 10.0, ref=f"U{number}")
            order = self.env["account.payment.order"].browse(
                bill.create_account_payment_line()["res_id"]
            )
            order.draft2open()
            bank = vendor.bank_ids
            bank.write(vals)
            with self.assertRaisesRegex(UserError, vendor.name):
                order.open2generated()
            self.assertFalse(order.payment_file_id)
            bank.write(dict.fromkeys(vals, True))
            order.open2generated()
            self.assertTrue(order.payment_file_id)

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

    def test_who_may_trust_an_account(self):
        """In the words of the screen, and a bookkeeper hears who to ask"""
        for lang in ("en_US", "nl_NL"):
            self.env["res.lang"]._activate_lang(lang)
        trust = self.env.ref("account.group_validate_bank_account")
        trust.with_context(lang="nl_NL").name = "Bankrekening bevestigen"
        users = {
            login: new_test_user(
                self.env,
                login,
                name=login,
                groups=groups,
                lang="nl_NL",
                company_id=self.company.id,
                company_ids=[Command.set(self.company.ids)],
            )
            for login, groups in (
                ("boek_trust", "account.group_account_user"),
                (
                    "baas_trust",
                    "account.group_account_user,account.group_validate_bank_account",
                ),
            )
        }
        vendor = self.vendors[0]
        bill = self.book(vendor, 100)
        order = self.env["account.payment.order"].browse(
            bill.create_account_payment_line()["res_id"]
        )
        vendor.bank_ids.allow_out_payment = False
        name = vendor.bank_ids._fields["allow_out_payment"]._description_string(
            self.env(context={"lang": "nl_NL"})
        )
        for login, user in users.items():
            order = order.with_user(user).with_context(lang="nl_NL")
            with self.assertRaises(UserError) as error, self.env.cr.savepoint():
                order.draft2open()
            text = str(error.exception)
            self.assertIn(name, text, login)
            self.assertNotIn("Geld versturen", text)
            number = text.replace(" ", "").count("NL20INGB0001234567")
            self.assertEqual(number, 1, text)
            for word in (trust.with_context(lang="nl_NL").name, "baas_trust"):
                (self.assertIn if login == "boek_trust" else self.assertNotIn)(
                    word, text
                )

    def test_no_iban_on_the_journal(self):
        """Without one there is no payment method: a bookkeeper hears who fills it in"""
        bill = self.book(self.vendors[0], 100)
        self.env["account.payment.method.line"].search(
            [("company_id", "=", self.company.id), ("payment_order_ok", "=", True)]
        ).unlink()
        users = [
            new_test_user(
                self.env,
                login,
                f"account.group_account_{role}",
                company_id=self.company.id,
                company_ids=[Command.set(self.company.ids)],
            )
            for login, role in (("boek_iban", "user"), ("baas_iban", "manager"))
        ]
        for user in users:
            Order = self.env["account.payment.order"].with_user(user)
            order = Order.new(
                {"payment_type": "outbound", "company_id": self.company.id}
            )
            text = order._onchange_pan_no_method()["warning"]["message"]
            self.assertIn("IBAN on the bank journal", text)
            is_boek = user.login == "boek_iban"
            self.assertEqual("administrator of Accounting" in text, is_boek)
            with self.assertRaisesRegex(UserError, "IBAN on the bank journal"):
                bill.with_user(user).create_account_payment_line()

    def test_undo_a_run(self):
        """Cancel after the file was made: the bill can be paid again, once"""
        bill = self.book(self.vendors[2], 100, ref="B3")
        order, _xml, _paid = self.run_order(bill)
        order.action_cancel()
        self.assertEqual(bill.amount_residual, 100)
        _order, _xml, paid = self.run_order(bill)
        self.assertEqual(list(paid.values()), [100.0])

    def test_old_screens(self):
        """A button on a screen that is old does nothing: no second file"""
        order, _xml, _paid = self.run_order(self.book(self.vendors[1], 100))
        file = order.payment_file_id
        for step in ("draft2open", "open2generated", "cancel2draft"):
            with self.assertRaisesRegex(UserError, "in status .* already"):
                getattr(order, step)()
        order.generated2uploaded()
        entries = order.payment_ids.move_id
        for step in ("open2generated", "generated2uploaded", "cancel2draft"):
            with self.assertRaisesRegex(UserError, "in status .* already"):
                getattr(order, step)()
        self.assertEqual(order.state, "uploaded")
        self.assertEqual(order.payment_file_id, file)
        self.assertEqual(order.payment_ids.move_id, entries)
        # The bank refused the file: that way back stays
        order.action_cancel()
        with self.assertRaisesRegex(UserError, "in status .* already"):
            order.action_cancel()
        order.cancel2draft()
        order.draft2open()
        order.open2generated()
        self.assertEqual(order.state, "generated")
