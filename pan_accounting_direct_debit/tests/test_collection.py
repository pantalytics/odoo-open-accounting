# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""From the invoice to the file for the bank."""

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal

from dateutil.relativedelta import relativedelta
from lxml import etree

from odoo import Command
from odoo.exceptions import AccessError, RedirectWarning, UserError
from odoo.tests import Form, tagged
from odoo.tools import file_open, mute_logger

from ..models.account_payment_method_line import bank_day, is_bank_day
from .common import CREDITOR, IBANS, OURS, DirectDebitCommon

XSD = "account_payment_sepa_direct_debit/data/{}.xsd"


@tagged("post_install", "-at_install")
class TestCollection(DirectDebitCommon):
    # The days of the bank ------------------------------------------------------------

    def test_bank_days(self):
        closed = [
            date(2027, 1, 1),
            date(2027, 3, 26),  # Good Friday
            date(2027, 3, 29),  # Easter Monday
            date(2026, 5, 1),
            date(2026, 12, 25),
            date(2026, 12, 26),
            date(2026, 12, 27),
        ]
        self.assertFalse([day for day in closed if is_bank_day(day)])
        # Ascension Day and King's Day are bank days
        self.assertTrue(
            is_bank_day(date(2027, 5, 6)) and is_bank_day(date(2027, 4, 27))
        )
        self.assertEqual(bank_day(date(2026, 12, 24), after=1), date(2026, 12, 28))
        self.assertEqual(bank_day(date(2027, 3, 25), after=2), date(2027, 3, 31))
        self.assertEqual(bank_day(date(2027, 1, 2)), date(2027, 1, 4))

    def test_collection_date(self):
        ask = self.method._pan_collection_date
        today = date(2027, 2, 1)  # a Monday
        self.assertEqual(ask(False, today=today), date(2027, 2, 3))
        self.assertEqual(ask(date(2027, 2, 14), today=today), date(2027, 2, 15))
        self.assertEqual(ask(today, date(2027, 1, 1), today), date(2027, 2, 3))
        self.assertEqual(ask(today, today, today), date(2027, 2, 15), "14 days notice")
        self.method.write({"pan_lead_days": 5, "pan_notice_days": 0})
        self.assertEqual(ask(today, today, today), date(2027, 2, 8))

    # The file --------------------------------------------------------------------------

    def test_file_in_every_version(self):
        mandates = [
            self.mandate(self.customers[0], pan_collected=True),
            self.mandate(self.customers[1], format="sepa_b2b"),
            self.mandate(self.customers[2], type="oneoff"),
            self.mandate(self.customers[3]),
        ]
        mandates[3].valid2final()
        amounts = [
            Decimal("100.10"),
            Decimal("200.20"),
            Decimal("0.01"),
            Decimal("33.33"),
        ]
        for version in ("pain.008.001.08", "pain.008.001.02", "pain.008.003.02"):
            self.method.payment_method_id.pain_version = version
            invoices = self.env["account.move"].concat(
                *(
                    self.invoice(float(amount), customer)
                    for amount, customer in zip(amounts, self.customers, strict=True)
                )
            )
            order = self.order(invoices)
            order.draft2open()
            order.open2generated()
            root = self.xml(order)
            with file_open(XSD.format(version), "rb") as schema:
                etree.XMLSchema(etree.parse(schema)).assertValid(root)
            total = sum(Decimal(n.text) for n in root.iterfind(".//{*}InstdAmt"))
            self.assertEqual(total, sum(amounts))
            self.assertEqual(Decimal(root.findtext(".//{*}GrpHdr/{*}CtrlSum")), total)
            self.assertEqual(root.findtext(".//{*}GrpHdr/{*}NbOfTxs"), "4")
            found = {}
            for block in root.iterfind(".//{*}PmtInf"):
                paid = [Decimal(n.text) for n in block.iterfind(".//{*}InstdAmt")]
                self.assertEqual(Decimal(block.findtext("{*}CtrlSum")), sum(paid))
                self.assertEqual(block.findtext("{*}BtchBookg"), "true")
                self.assertEqual(block.findtext("{*}CdtrAcct/{*}Id/{*}IBAN"), OURS)
                self.assertEqual(
                    block.findtext("{*}CdtrSchmeId//{*}Othr/{*}Id"), CREDITOR
                )
                self.assertEqual(
                    block.findtext("{*}ReqdColltnDt"),
                    self.method._pan_collection_date(self.today).isoformat(),
                )
                for node in block.iterfind("{*}DrctDbtTxInf"):
                    found[node.findtext(".//{*}MndtId")] = (
                        block.findtext("{*}PmtTpInf/{*}SeqTp"),
                        block.findtext("{*}PmtTpInf/{*}LclInstrm/{*}Cd"),
                        node.findtext("{*}DbtrAcct/{*}Id/{*}IBAN"),
                        node.findtext(".//{*}AmdmntInd"),
                    )
            self.assertEqual(
                [found[m.unique_mandate_reference] for m in mandates],
                [
                    ("RCUR", "CORE", IBANS[0], None),
                    ("FRST", "B2B", IBANS[1], None),
                    ("OOFF", "CORE", IBANS[2], None),
                    ("FNAL", "CORE", IBANS[3], None),
                ],
            )
            order.action_cancel()

    def test_first_and_then_recurring(self):
        """One payment is the first, also with two due dates in one order"""
        mandate = self.mandate()
        early, late = self.invoice(10), self.invoice(20, days=40)
        order = self.collect(early | late)
        lots = order.payment_lot_ids.sorted("date")
        self.assertEqual(lots.mapped("sequence_type"), ["FRST", "RCUR"])
        self.assertEqual(lots.mapped("amount"), [10, 20])
        self.assertEqual(mandate.last_debit_date, lots[1].date)
        order = self.collect(self.invoice(30))
        self.assertEqual(order.payment_lot_ids.sequence_type, "RCUR")

    def test_two_orders_with_a_new_mandate(self):
        self.mandate()
        self.order(self.invoice(10)).draft2open()
        order = self.order(self.invoice(20))
        order.draft2open()
        self.assertEqual(order.payment_lot_ids.sequence_type, "RCUR")

    def test_other_bank_account_is_told_once(self):
        mandate = self.mandate(pan_collected=True)
        mandate.partner_bank_id = self.account(self.customers[0], "NL02ABNA0123456789")
        for version in ("pain.008.001.08", "pain.008.001.02"):
            self.method.payment_method_id.pain_version = version
            order = self.order(self.invoice(10))
            order.draft2open()
            order.open2generated()
            info = self.xml(order).find(".//{*}MndtRltdInf")
            self.assertEqual(info.findtext("{*}AmdmntInd"), "true")
            self.assertEqual(
                info.findtext("{*}AmdmntInfDtls/{*}OrgnlDbtrAcct/{*}Id/{*}Othr/{*}Id"),
                "SMNDA",
            )
            with file_open(XSD.format(version), "rb") as schema:
                etree.XMLSchema(etree.parse(schema)).assertValid(self.xml(order))
            if version == "pain.008.001.08":
                order.action_cancel()
                self.assertTrue(mandate.pan_account_changed)
        order.generated2uploaded()
        self.assertFalse(mandate.pan_account_changed)
        order = self.order(self.invoice(10))
        order.draft2open()
        order.open2generated()
        self.assertIsNone(self.xml(order).find(".//{*}AmdmntInd"))

    # Amounts ----------------------------------------------------------------------------

    def test_credit_notes_and_part_payments(self):
        """Per customer and day: what is open, less the credit notes, whatever their day"""
        self.mandate(self.customers[0])
        self.mandate(self.customers[1])
        first, second = self.customers[:2]
        moves = (
            self.invoice(100, first)
            | self.invoice(250.55, first, days=40)
            | self.invoice(120.25, first, days=5, move_type="out_refund")
            | self.invoice(80, second)
            | self.invoice(30, second, move_type="out_refund", days=60)
        )
        paid = self.invoice(500, second)
        cash = self.company_data["default_journal_cash"]
        cash.inbound_payment_method_line_ids.payment_account_id = (
            self.method.payment_account_id.copy({"code": "101999"})
        )
        self.env["account.payment.register"].with_context(
            active_model="account.move", active_ids=paid.ids
        ).create(
            {
                "amount": 125.5,
                "journal_id": self.company_data["default_journal_cash"].id,
            }
        ).action_create_payments()
        order = self.collect(moves | paid)
        got = defaultdict(Decimal)
        for node in self.xml(order).iterfind(".//{*}DrctDbtTxInf"):
            got[node.findtext(".//{*}DbtrAcct//{*}IBAN")] += Decimal(
                node.findtext("{*}InstdAmt")
            )
        self.assertEqual(
            got, {IBANS[0]: Decimal("230.30"), IBANS[1]: Decimal("424.50")}
        )
        # 120.25 does not fit in the 100 of the first day
        self.assertEqual(
            sorted(order.payment_ids.mapped("amount")), [100.0, 130.3, 424.5]
        )
        self.assertEqual(set((moves | paid).mapped("amount_residual")), {0.0})
        self.assertEqual(
            self.balance(self.method.payment_account_id), Decimal("654.80")
        )

    def test_a_batch_by_due_date(self):
        for customer in self.customers[:3]:
            self.mandate(customer)
        first, second, third = self.customers[:3]
        due = self.invoice(100, first)
        credit = self.invoice(30, first, move_type="out_refund", days=60)
        later = self.invoice(50, first, days=30)
        self.invoice(10, second)
        self.invoice(25, second, move_type="out_refund")
        other = self.invoice(40, third)
        other.preferred_payment_method_line_id = False
        order = self.env["account.payment.order"].create(
            {
                "payment_type": "inbound",
                "payment_method_line_id": self.method.id,
                "journal_id": self.bank.id,
            }
        )
        wizard = (
            self.env["account.payment.line.create"]
            .with_context(active_model=order._name, active_id=order.id)
            .create({"date_type": "due", "due_date": self.today + timedelta(7)})
        )
        wizard.populate()
        self.assertEqual(wizard.move_line_ids.move_id, due | credit)
        self.assertNotIn(later, wizard.move_line_ids.move_id)
        old = due.mandate_id
        old.cancel()
        new = self.mandate(first)
        wizard.create_payment_lines()
        self.assertEqual(order.payment_line_ids.mandate_id, new)
        order.draft2open()
        self.assertEqual(order.payment_ids.amount, 70)

    def test_credit_note_alone(self):
        self.mandate()
        order = self.order(self.invoice(10, move_type="out_refund"))
        with self.assertRaisesRegex(UserError, "negative"):
            order.draft2open()

    def test_part_of_an_invoice(self):
        """The bookkeeper collects less, and the rest later"""
        self.mandate()
        invoice = self.invoice(100)
        order = self.order(invoice)
        order.payment_line_ids.amount_currency = 40
        order.draft2open()
        order.open2generated()
        order.generated2uploaded()
        self.assertEqual(invoice.amount_residual, 60)
        self.assertEqual(self.collect(invoice).payment_ids.amount, 60)

    # Refused by name -------------------------------------------------------------------

    def test_no_creditor_identifier(self):
        self.mandate()
        self.company.sepa_creditor_identifier = False
        order = self.order(self.invoice(10))
        with self.assertRaisesRegex(RedirectWarning, "creditor identifier"):
            order.draft2open()
        # Who may not open the settings is not sent there
        with self.assertRaisesRegex(UserError, "creditor identifier") as caught:
            order.with_user(self.bookkeeper).draft2open()
        self.assertNotIsInstance(caught.exception, RedirectWarning)
        self.assertIn("Ask an administrator", str(caught.exception))
        self.method.sepa_creditor_identifier = CREDITOR
        order.draft2open()

    def test_no_mandate(self):
        invoice = self.invoice(10)
        self.assertFalse(invoice.pan_collection_date)
        with self.assertRaisesRegex(UserError, "Customer 0 has no valid mandate"):
            self.order(invoice)
        # Signed after the invoice was sent
        mandate = self.mandate()
        self.assertEqual(self.order(invoice).payment_line_ids.mandate_id, mandate)

    def test_mandate_that_ended(self):
        for end, said in (
            (lambda m: m.cancel(), "is revoked"),
            (lambda m: m.write({"state": "expired"}), "has expired"),
            (
                lambda m: m.write({"pan_end_date": self.today + timedelta(1)}),
                "can be used until",
            ),
            (
                lambda m: m.write(
                    {"signature_date": self.today - relativedelta(months=36)}
                ),
                "can be used until",
            ),
        ):
            for step in ("draft2open", "open2generated"):
                customer = self.customers[1]
                mandate = self.mandate(customer)
                order = self.order(self.invoice(10, customer))
                if step == "open2generated":
                    order.draft2open()
                end(mandate)
                with self.assertRaisesRegex(
                    UserError,
                    f"{mandate.unique_mandate_reference} of Customer 1 {said}",
                ):
                    getattr(order, step)()
                order.action_cancel()
                order.unlink()
                if mandate.state == "valid":
                    mandate.cancel()

    def test_one_off_is_for_one_payment(self):
        self.mandate(type="oneoff")
        order = self.order(self.invoice(10) | self.invoice(20, days=40))
        with self.assertRaisesRegex(UserError, "one collection only"):
            order.draft2open()
        order.write(
            {"date_prefered": "fixed", "date_scheduled": self.today + timedelta(50)}
        )
        order.draft2open()
        self.assertEqual(order.payment_ids.amount, 30)

    def test_new_mandate_after_the_old_one(self):
        old = self.mandate()
        invoice = self.invoice(10)
        old.cancel()
        with self.assertRaisesRegex(UserError, "is revoked"):
            self.order(invoice)
        new = self.mandate()
        self.assertEqual(self.order(invoice).payment_line_ids.mandate_id, new)
        self.assertEqual(invoice.mandate_id, new)

    def test_bank_account_changed_after_confirming(self):
        mandate = self.mandate()
        order = self.order(self.invoice(10))
        new = self.account(self.customers[0], "NL02ABNA0123456789")
        mandate.partner_bank_id = new
        self.assertEqual(order.payment_line_ids.partner_bank_id, new)
        order.draft2open()
        with self.assertRaisesRegex(UserError, order.name):
            mandate.partner_bank_id = self.customers[0].bank_ids - new
        order.open2generated()
        self.assertEqual(
            self.xml(order).findtext(".//{*}DbtrAcct//{*}IBAN"), "NL02ABNA0123456789"
        )

    def test_never_twice(self):
        self.mandate()
        invoice = self.invoice(100)
        order = self.order(invoice)
        with self.assertRaises(UserError):
            invoice.create_account_payment_line()
        second = order.copy({"payment_line_ids": []})
        invoice.line_ids.filtered(
            lambda ln: ln.account_id.account_type == "asset_receivable"
        ).create_payment_line_from_move_line(second)
        order.draft2open()
        with self.assertRaisesRegex(
            UserError, f"collected already with order {order.name}"
        ):
            second.draft2open()
        order.open2generated()
        order.generated2uploaded()
        with self.assertRaisesRegex(UserError, "paid already"):
            second.draft2open()
        with self.assertRaises(UserError):
            invoice.create_account_payment_line()
        for step in ("draft2open", "open2generated", "generated2uploaded"):
            with self.assertRaisesRegex(UserError, "Reload the page"):
                getattr(order, step)()

    def test_paid_in_the_meantime(self):
        self.mandate()
        invoice = self.invoice(100)
        order = self.order(invoice)
        order.draft2open()
        self.env["account.payment.register"].with_context(
            active_model="account.move", active_ids=invoice.ids
        ).create({}).action_create_payments()
        with self.assertRaisesRegex(UserError, "paid already"):
            order.open2generated()

    def test_invoice_that_changed(self):
        self.mandate()
        for amount in (150, 60):
            invoice = self.invoice(100)
            order = self.order(invoice)
            invoice.button_draft()
            with self.assertRaisesRegex(UserError, "is not posted"):
                order.draft2open()
            invoice.invoice_line_ids.price_unit = amount
            invoice.action_post()
            with self.assertRaisesRegex(UserError, "changed"):
                order.draft2open()
            order.payment_line_ids.amount_currency = amount
            order.draft2open()
            self.assertEqual(order.payment_ids.amount, amount)
            order.action_cancel()
            order.unlink()

    def test_only_euro(self):
        self.mandate()
        dollar = self.env.ref("base.USD")
        dollar.active = True
        with self.assertRaisesRegex(UserError, "USD"):
            self.order(self.invoice(10, currency_id=dollar.id))

    def test_a_company_that_does_not_keep_its_books_in_euro(self):
        pound = self.env.ref("base.GBP")
        pound.active = True
        company = self.setup_other_company(name="Pounds", currency_id=pound.id)[
            "company"
        ]
        company.sepa_creditor_identifier = CREDITOR
        self.eur.rate_ids.filtered(lambda r: r.company_id == company).unlink()
        self.env["res.currency.rate"].create(
            {
                "name": "2020-01-01",
                "currency_id": self.eur.id,
                "company_id": company.id,
                "rate": 1.25,
            }
        )
        journal = self.env["account.journal"].create(
            {
                "name": "Euro bank",
                "code": "EURB",
                "type": "bank",
                "company_id": company.id,
                "currency_id": self.eur.id,
                "bank_account_id": self.account(
                    company.partner_id, "NL39RABO0300065264"
                ).id,
            }
        )
        method = self.direct_debit(journal)
        self.assertEqual(len(method), 1)
        customer = self.customers[0].with_company(company)
        customer.property_inbound_payment_method_line_id = method
        env = self.env(context={**self.env.context, "allowed_company_ids": company.ids})
        mandate = self.mandate(company_id=company.id)
        invoice = env["account.move"].create(
            {
                "move_type": "out_invoice",
                "partner_id": customer.id,
                "currency_id": self.eur.id,
                "invoice_date": self.today - timedelta(20),
                "invoice_line_ids": [
                    Command.create({"name": "A", "price_unit": 125, "tax_ids": []})
                ],
            }
        )
        invoice.action_post()
        self.assertEqual(invoice.mandate_id, mandate)
        order = env["account.payment.order"].browse(
            invoice.create_account_payment_line()["res_id"]
        )
        order.draft2open()
        order.open2generated()
        order.generated2uploaded()
        self.assertEqual(self.xml(order).findtext(".//{*}InstdAmt"), "125.00")
        self.assertEqual(
            self.balance(method.payment_account_id, company=company), Decimal("100.00")
        )
        line = (
            env["account.bank.statement.line"]
            .with_context(_test_account_reconcile_oca=True)
            .create(
                {
                    "journal_id": journal.id,
                    "date": order.payment_lot_ids.date,
                    "payment_ref": order.payment_lot_ids.name,
                    "amount": 125,
                }
            )
        )
        self.assertTrue(line.is_reconciled)
        self.assertEqual(
            self.balance(method.payment_account_id, company=company), Decimal("0.00")
        )

    def test_too_early(self):
        self.mandate()
        order = self.order(self.invoice(10, days=40))
        order.write({"date_prefered": "now"})
        with self.assertRaisesRegex(UserError, "is due on"):
            order.draft2open()

    def test_too_late_for_the_file(self):
        self.mandate()
        order = self.order(self.invoice(10))
        order.draft2open()
        order.payment_line_ids.date = self.today
        with self.assertRaisesRegex(UserError, "too late"):
            order.open2generated()

    # Undone --------------------------------------------------------------------------------

    def test_cancel_and_again(self):
        """Nothing was collected, so nothing is left of it on the mandate"""
        last = self.today - timedelta(5)
        for vals in (
            {"last_debit_date": last, "pan_account_changed": True},
            {"type": "oneoff"},
            {},
        ):
            mandate = self.mandate(**vals)
            before = mandate._pan_memory()
            invoice = self.invoice(100, mandate_id=mandate.id)
            order = self.collect(invoice)
            self.assertNotEqual(mandate._pan_memory(), before)
            self.assertEqual(invoice.amount_residual, 0)
            order.action_cancel()
            self.assertEqual(mandate._pan_memory(), before)
            self.assertEqual(invoice.amount_residual, 100)
            self.assertEqual(invoice.payment_state, "not_paid")
            order.cancel2draft()
            order.draft2open()
            order.open2generated()
            order.generated2uploaded()
            self.assertEqual(invoice.amount_residual, 0)
            mandate.exists().filtered(lambda m: m.state == "valid").cancel()

    # The invoice ----------------------------------------------------------------------------

    def html(self, invoice):
        return " ".join(
            self.env["ir.actions.report"]
            ._render_qweb_html("account.report_invoice", invoice.ids)[0]
            .decode()
            .replace("\xa0", " ")
            .split()
        )

    def test_the_invoice_tells_the_customer(self):
        mandate = self.mandate()
        invoice = self.invoice(1210.5, days=30)
        day = bank_day(self.today + timedelta(30))
        self.assertEqual(invoice.pan_collection_date, day)
        text = self.html(invoice)
        for part in (
            day.strftime("%m/%d/%Y"),
            "1,210.50",
            mandate.partner_bank_id.acc_number,
            mandate.unique_mandate_reference,
            CREDITOR,
        ):
            self.assertIn(part, text)
        self.assertNotIn("Payment Communication", text)
        mandate.cancel()
        text = self.html(invoice)
        self.assertNotIn("We will collect", text)
        self.assertIn("Payment Communication", text)

    def test_in_the_language_of_the_customer(self):
        self.env["res.lang"]._activate_lang("nl_NL")
        self.mandate()
        self.customers[0].lang = "nl_NL"
        text = self.html(self.invoice(1210.5, days=30))
        self.assertIn("Wij incasseren 1.210,50 € op", text)
        self.assertNotIn("We will collect", text)

    def test_menus_and_the_way_back(self):
        self.env["res.lang"]._activate_lang("nl_NL")
        company = self.env["res.company"]
        company._pan_arrange_direct_debit()
        ours = self.env.ref("pan_accounting_direct_debit.menu_direct_debit")
        self.assertEqual(len(ours.child_id), 3)
        orders = self.env.ref(
            "account_payment_batch_oca.account_payment_order_inbound_menu"
        ).with_context(lang="nl_NL")
        self.assertEqual(orders.name, "Incasso-opdrachten")
        returns = self.env.ref("account_payment_return.payment_return_menu")
        returns = returns.with_context(lang="nl_NL")
        name = returns.name
        company._pan_direct_debit_menus_back()
        self.assertFalse(ours.child_id)
        self.assertEqual(orders.with_context(lang="en_US").name, "Debit Orders")
        self.assertNotEqual(returns.name, name)

    def test_the_invoice_tells_the_day_of_the_order(self):
        self.mandate()
        invoice = self.invoice(100)
        order = self.order(invoice)
        order.write(
            {"date_prefered": "fixed", "date_scheduled": self.today + timedelta(20)}
        )
        order.draft2open()
        day = bank_day(self.today + timedelta(20))
        self.assertEqual(order.payment_lot_ids.date, day)
        invoice.invalidate_recordset(["pan_collection_date"])
        self.assertEqual(invoice.pan_collection_date, day)

    def test_payment_term_in_parts(self):
        self.mandate()
        term = self.env["account.payment.term"].create(
            {
                "name": "30% first",
                "line_ids": [
                    Command.create(
                        {"value": "percent", "value_amount": part, "nb_days": n}
                    )
                    for part, n in ((30, 20), (70, 60))
                ],
            }
        )
        invoice = self.invoice(1000, invoice_payment_term_id=term.id)
        items = invoice.line_ids.filtered("date_maturity")
        self.assertEqual(len(items), 2)
        self.assertEqual(self.html(invoice).count("We will collect"), 2)
        order = self.collect(invoice)
        self.assertEqual(
            sorted(order.payment_lot_ids.mapped("amount")),
            [300.0, 700.0],
        )

    def test_form_without_a_mandate(self):
        """The customer signs later: the invoice does not wait for that"""
        with Form(
            self.env["account.move"].with_context(default_move_type="out_invoice")
        ) as form:
            form.partner_id = self.customers[2]
        self.assertFalse(form.record.mandate_id)

    def test_mandate_form(self):
        mandate = self.mandate()
        html = self.env["ir.actions.report"]._render_qweb_html(
            "account_payment_sepa_direct_debit.sepa_direct_debit_mandate", mandate.ids
        )[0]
        text = html.decode()
        self.assertEqual(text.count(self.company.name), 3)
        for part in (mandate.unique_mandate_reference, CREDITOR, "Customer 0"):
            self.assertIn(part, text)
        self.company.sepa_creditor_identifier = False
        self.method.sepa_creditor_identifier = "DE98ZZZ09999999999"
        html = self.env["ir.actions.report"]._render_qweb_html(
            "account_payment_sepa_direct_debit.sepa_direct_debit_mandate", mandate.ids
        )[0]
        self.assertIn("DE98ZZZ09999999999", html.decode())

    # Who ------------------------------------------------------------------------------------

    def test_roles(self):
        self.mandate()
        invoice = self.invoice(10)
        reader = self.make_user("dd_reader", "account.group_account_readonly")
        with (
            self.assertRaises(AccessError),
            mute_logger("odoo.addons.base.models.ir_rule"),
        ):
            invoice.with_user(reader).create_account_payment_line()
        order = self.collect(invoice.with_user(self.bookkeeper))
        self.assertEqual(order.state, "uploaded")
        self.assertEqual(order.with_user(reader).payment_lot_ids.amount, 10)

    def test_who_sends_invoices(self):
        """Without the orders: the text for the customer is the same"""
        self.mandate()
        seller = self.make_user("dd_seller", "account.group_account_invoice")
        invoice = self.invoice(100)
        self.order(invoice).draft2open()
        self.env.invalidate_all()
        mine = invoice.with_user(seller)
        self.assertEqual(mine.pan_collection_date, invoice.pan_collection_date)
        self.assertEqual(len(mine._pan_collection_texts()), 1)
        with (
            self.assertRaises(AccessError),
            mute_logger("odoo.addons.base.models.ir_rule"),
        ):
            self.invoice(10).with_user(seller).create_account_payment_line()

    def test_copies_are_new(self):
        mandate = self.mandate()
        order = self.collect(self.invoice(100))
        copy = order.copy()
        self.assertEqual(copy.state, "draft")
        self.assertFalse(copy.payment_ids or copy.pan_mandates_before)
        self.assertFalse(mandate.copy().pan_collected)

    def test_a_branch_collects_for_itself(self):
        """With its own bank, mandate and identifier"""
        branch = self.env["res.company"].create(
            {"name": "Branch", "parent_id": self.company.id, "currency_id": self.eur.id}
        )
        self.cr.precommit.run()
        self.env.user.company_ids |= branch
        branch.sepa_creditor_identifier = CREDITOR
        journal = self.env["account.journal"].create(
            {
                "name": "Branch bank",
                "code": "BRB",
                "type": "bank",
                "company_id": branch.id,
                "bank_account_id": self.account(
                    branch.partner_id, "NL39RABO0300065264"
                ).id,
            }
        )
        method = self.direct_debit(journal)
        customer = self.customers[0].with_company(branch)
        customer.property_inbound_payment_method_line_id = method
        ours, theirs = self.mandate(), self.mandate(company_id=branch.id)
        invoices = self.invoice(10) | self.invoice(20, company_id=branch.id)
        self.assertEqual(invoices[0].mandate_id, ours)
        self.assertEqual(invoices[1].mandate_id, theirs)
        for invoice, bank in zip(invoices, (self.bank, journal), strict=True):
            self.assertEqual(self.collect(invoice).journal_id, bank)
