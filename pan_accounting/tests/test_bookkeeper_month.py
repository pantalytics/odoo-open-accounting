# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""A bookkeeper's month: import the statement, match it, remind, pay, depreciate, report, close.

Everything is done as a user of the group Bookkeeper, not as an administrator, except the
asset profile, and the lock dates: those are for the group Administrator of Accounting,
which needs no right on Settings."""

import base64

from dateutil.relativedelta import relativedelta
from lxml import etree

from odoo import Command, fields
from odoo.exceptions import RedirectWarning, UserError
from odoo.tests import Form, new_test_user, tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

IBAN = "NL91ABNA0417164300"
CAMT = """<?xml version="1.0" encoding="UTF-8"?>
<Document xmlns="urn:iso:std:iso:20022:tech:xsd:camt.053.001.02"><BkToCstmrStmt>
<GrpHdr><MsgId>TEST-1</MsgId><CreDtTm>{day}T10:00:00</CreDtTm></GrpHdr>
<Stmt><Id>TEST-1/1</Id><CreDtTm>{day}T10:00:00</CreDtTm>
<Acct><Id><IBAN>{iban}</IBAN></Id><Ccy>EUR</Ccy></Acct>
<Bal><Tp><CdOrPrtry><Cd>OPBD</Cd></CdOrPrtry></Tp><Amt Ccy="EUR">0.00</Amt><CdtDbtInd>CRDT</CdtDbtInd><Dt><Dt>{day}</Dt></Dt></Bal>
<Bal><Tp><CdOrPrtry><Cd>CLBD</Cd></CdOrPrtry></Tp><Amt Ccy="EUR">985.00</Amt><CdtDbtInd>CRDT</CdtDbtInd><Dt><Dt>{day}</Dt></Dt></Bal>
<Ntry><Amt Ccy="EUR">1000.00</Amt><CdtDbtInd>CRDT</CdtDbtInd><Sts>BOOK</Sts><BookgDt><Dt>{day}</Dt></BookgDt><ValDt><Dt>{day}</Dt></ValDt>
<AcctSvcrRef>REF-1</AcctSvcrRef><NtryDtls><TxDtls><RltdPties><Dbtr><Nm>partner_a</Nm></Dbtr></RltdPties>
<RmtInf><Ustrd>{ref}</Ustrd></RmtInf></TxDtls></NtryDtls></Ntry>
<Ntry><Amt Ccy="EUR">15.00</Amt><CdtDbtInd>DBIT</CdtDbtInd><Sts>BOOK</Sts><BookgDt><Dt>{day}</Dt></BookgDt><ValDt><Dt>{day}</Dt></ValDt>
<AcctSvcrRef>REF-2</AcctSvcrRef><NtryDtls><TxDtls><RmtInf><Ustrd>Bank costs</Ustrd></RmtInf></TxDtls></NtryDtls></Ntry>
</Stmt></BkToCstmrStmt></Document>"""


@tagged("post_install", "-at_install")
class TestBookkeeperMonth(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        eur = cls.env.ref("base.EUR")
        eur.active = True
        if cls.company.currency_id != eur:
            cls.company.currency_id = eur
        cls.bank = cls.company_data["default_journal_bank"]
        cls.bank.bank_account_id = cls.env["res.partner.bank"].create(
            {
                "acc_number": IBAN,
                "partner_id": cls.company.partner_id.id,
                "allow_out_payment": True,
            }
        )
        cls.bookkeeper = new_test_user(
            cls.env,
            login="pan_bookkeeper",
            groups="base.group_user,account.group_account_user",
            company_id=cls.company.id,
            company_ids=[Command.set(cls.company.ids)],
        )
        cls.today = fields.Date.context_today(cls.company)

    def as_bookkeeper(self, model):
        return self.env[model].with_user(self.bookkeeper).with_company(self.company)

    def book(self, move_type, amount, day=None, partner=None, **vals):
        move = self.as_bookkeeper("account.move").create(
            {
                "move_type": move_type,
                "partner_id": (partner or self.partner_a).id,
                "invoice_date": day or self.today,
                "invoice_payment_term_id": False,
                "invoice_date_due": day or self.today,
                "invoice_line_ids": [
                    Command.create(
                        {"name": "Work", "price_unit": amount, "tax_ids": []}
                    )
                ],
                **vals,
            }
        )
        move.action_post()
        return move

    def rows(self, xmlid, pivot=None):
        """{kpi name: value of the first column} of a report, as the bookkeeper sees it."""
        report = (
            self.env.ref(xmlid).with_user(self.bookkeeper).with_company(self.company)
        )
        matrix = report.with_context(
            mis_pivot_date=pivot or self.today
        )._compute_matrix()
        out = {}
        for row in matrix.iter_rows():
            if not row.account_id:
                cell = next(iter(row.iter_cells()), None)
                out[row.kpi.name] = float(cell.val or 0.0) if cell else 0.0
        return out

    def test_statement_import_and_reconcile(self):
        invoice = self.book("out_invoice", 1000.0)
        data = CAMT.format(day=self.today, iban=IBAN, ref=invoice.name)
        wizard = self.as_bookkeeper("account.statement.import").create(
            {
                "statement_file": base64.b64encode(data.encode()),
                "statement_filename": "statement.xml",
            }
        )
        result = wizard._import_file()
        lines = (
            self.as_bookkeeper("account.bank.statement")
            .browse(result["statement_ids"])
            .line_ids
        )
        self.assertEqual(sorted(lines.mapped("amount")), [-15.0, 1000.0])
        receipt = lines.filtered(lambda line: line.amount > 0)
        # The invoice number is in the description, so the match is there already. Outside
        # tests OCA's module confirms it during the import.
        if not receipt.is_reconciled:
            self.assertTrue(receipt.can_reconcile)
            receipt.reconcile_bank_line()
        self.assertTrue(receipt.is_reconciled)
        self.assertEqual(invoice.payment_state, "paid")
        # the same file twice brings nothing twice
        again = self.as_bookkeeper("account.statement.import").create(
            {
                "statement_file": base64.b64encode(data.encode()),
                "statement_filename": "statement.xml",
            }
        )
        with self.assertRaises(UserError):
            again._import_file()

    def test_customer_pays_too_much(self):
        """The rest stays open on the customer, and Reconcile works."""
        invoice = self.book("out_invoice", 100.0)
        line = self.as_bookkeeper("account.bank.statement.line").create(
            {
                "journal_id": self.bank.id,
                "date": self.today,
                "payment_ref": "Order 77",
                "partner_id": self.partner_a.id,
                "amount": 125.0,
            }
        )
        line._add_account_move_line(
            invoice.line_ids.filtered(lambda item: item.display_type == "payment_term")
        )
        self.assertTrue(line.can_reconcile)
        line.reconcile_bank_line()
        self.assertEqual(invoice.payment_state, "paid")
        rest = line.move_id.line_ids.filtered(
            lambda item: (
                item.amount_residual
                and item.account_id == self.partner_a.property_account_receivable_id
            )
        )
        self.assertEqual(rest.amount_residual, -25.0)
        self.assertEqual(rest.partner_id, self.partner_a)

    def test_write_off_with_tax(self):
        """The customer pays 121 and keeps 12.10 as a discount: 10 less turnover and 2.10
        less tax."""
        tax = self.env["account.tax"].create(
            {
                "name": "21% included",
                "amount": 21.0,
                "type_tax_use": "sale",
                "price_include_override": "tax_included",
                "company_id": self.company.id,
            }
        )
        discount = self.company_data["default_account_revenue"].copy(
            {"name": "Discounts"}
        )
        model = self.env["account.reconcile.model"].create(
            {
                "name": "Discount",
                "company_id": self.company.id,
                "line_ids": [
                    Command.create(
                        {
                            "account_id": discount.id,
                            "amount_type": "percentage",
                            "amount_string": "100",
                            "label": "Discount",
                            "tax_ids": [Command.set(tax.ids)],
                        }
                    )
                ],
            }
        )
        invoice = self.book("out_invoice", 133.1)
        line = self.as_bookkeeper("account.bank.statement.line").create(
            {
                "journal_id": self.bank.id,
                "date": self.today,
                "payment_ref": "Order 78",
                "partner_id": self.partner_a.id,
                "amount": 121.0,
            }
        )
        line._add_account_move_line(
            invoice.line_ids.filtered(lambda item: item.display_type == "payment_term"),
            keep_current=True,
        )
        # the invoice for its whole amount, so 12.10 is left to write off
        data = line.reconcile_data_info
        item = next(row for row in data["data"] if row["kind"] == "other")
        line.reconcile_data_info = {**data, "manual_reference": item["reference"]}
        line.button_manual_reference_full_paid()
        data = line.reconcile_data_info
        off = next(
            row for row in data["data"] if not row["id"] and row["kind"] != "suspense"
        )
        line.reconcile_data_info = {
            **data,
            "data": [row for row in data["data"] if row != off],
        }
        with Form(
            line,
            view="account_reconcile_oca.bank_statement_line_form_reconcile_view",
        ) as form:
            form.manual_model_id = model
        self.assertTrue(line.can_reconcile)
        line.reconcile_bank_line()
        self.assertEqual(invoice.payment_state, "paid")
        items = line.move_id.line_ids
        self.assertEqual(
            items.filtered(
                lambda x: x.account_id == discount and not x.tax_line_id
            ).balance,
            10.0,
        )
        self.assertEqual(items.filtered("tax_line_id").balance, 2.1)
        self.assertFalse(line.move_id.line_ids.filtered(lambda x: not x.balance))

    def test_match_with_an_invoice_of_a_locked_period(self):
        """A period with open bank transactions is not locked. After the lock, its open
        invoices are still matched, and its entries stay as they are."""
        last_month = self.today.replace(day=1) - relativedelta(days=1)
        invoices = [self.book("out_invoice", 100.0, last_month) for _i in range(2)]
        Line = self.as_bookkeeper("account.bank.statement.line")
        vals = {
            "journal_id": self.bank.id,
            "payment_ref": "Order 79",
            "partner_id": self.partner_a.id,
            "amount": 100.0,
        }
        lines = [Line.create({**vals, "date": d}) for d in (last_month, self.today)]

        def match(line, invoice):
            line._add_account_move_line(
                invoice.line_ids.filtered(lambda x: x.display_type == "payment_term"),
                keep_current=False,
            )
            line.reconcile_bank_line()

        with self.assertRaises(RedirectWarning), self.env.cr.savepoint():
            self.company.fiscalyear_lock_date = last_month
        match(lines[0], invoices[0])
        self.env.flush_all()
        self.company.fiscalyear_lock_date = last_month
        before = invoices[1].line_ids.mapped(lambda x: (x.date, x.balance))
        match(lines[1], invoices[1])
        self.assertEqual([m.payment_state for m in invoices], ["paid", "paid"])
        self.assertEqual(
            invoices[1].line_ids.mapped(lambda x: (x.date, x.balance)), before
        )
        with self.assertRaises(UserError), self.env.cr.savepoint():
            lines[0].unreconcile_bank_line()
        self.assertTrue(lines[0].is_reconciled)

    def test_drop_an_invoice_in_dollars(self):
        """Its exchange difference goes with it."""
        dollar = self.setup_other_currency("USD", rates=[("2016-01-01", 2.0)])
        self.env["res.currency.rate"].create(
            {
                "name": self.today,
                "rate": 4.0,
                "currency_id": dollar.id,
                "company_id": self.company.id,
            }
        )
        invoice = self.book(
            "out_invoice",
            200.0,
            self.today - relativedelta(days=20),
            currency_id=dollar.id,
        )
        item = invoice.line_ids.filtered(
            lambda line: line.display_type == "payment_term"
        )
        line = self.as_bookkeeper("account.bank.statement.line").create(
            {
                "journal_id": self.bank.id,
                "date": self.today,
                "payment_ref": "Dollars",
                "amount": 500.0,
            }
        )
        line._add_account_move_line(item)
        kinds = [
            x.get("is_exchange_counterpart") for x in line.reconcile_data_info["data"]
        ]
        self.assertIn(True, kinds)
        line._add_account_move_line(item)
        kinds = [
            x.get("is_exchange_counterpart") for x in line.reconcile_data_info["data"]
        ]
        self.assertNotIn(True, kinds)
        self.assertFalse(line.can_reconcile)

    def test_bank_fees_go_to_bank_costs(self):
        template = self.env["account.chart.template"].with_company(self.company)
        model = template.ref("bank_fees_reco")
        account = model.line_ids.account_id
        account.name = "Bank charges"
        first = self.env["account.account"].create(
            {"name": "Gross wages", "code": "0000", "account_type": "expense"}
        )
        model.line_ids.account_id = first
        template._pan_set_bank_fees_account(self.company)
        self.assertEqual(model.line_ids.account_id, account)
        # an own choice stays
        own = self.company_data["default_account_expense"]
        model.line_ids.account_id = own
        template._pan_set_bank_fees_account(self.company)
        self.assertEqual(model.line_ids.account_id, own)

    def test_follow_up_needs_no_setup(self):
        self.assertTrue(self.company.credit_policy_id)
        invoice = self.book("out_invoice", 500.0, self.today - relativedelta(days=15))
        self.partner_a.email = "customer@example.com"
        run = self.as_bookkeeper("credit.control.run").create({"date": self.today})
        run.generate_credit_lines()
        line = run.line_ids.filtered(lambda item: item.invoice_id == invoice)
        self.assertEqual(
            (line.level, line.balance_due, line.channel), (1, 500.0, "email")
        )
        run.set_to_ready_lines()
        run.run_channel_action()
        self.assertIn(line.state, ("queued", "sent"))

    def test_pay_bills_with_a_sepa_file(self):
        method = self.bank.outbound_payment_method_line_ids.filtered(
            lambda m: m.code == "sepa_credit_transfer"
        )
        self.assertEqual(len(method), 1)
        account = self.env["res.partner.bank"].create(
            {
                "acc_number": "NL20INGB0001234567",
                "partner_id": self.partner_b.id,
                "allow_out_payment": True,
            }
        )
        bills = self.env["account.move"]
        for number, amount in enumerate((100.0, 250.0)):
            bills |= self.book(
                "in_invoice",
                amount,
                partner=self.partner_b,
                ref=f"BILL-{number}",
                partner_bank_id=account.id,
            )
        action = bills.with_user(self.bookkeeper).create_account_payment_line()
        order = self.as_bookkeeper("account.payment.order").browse(action["res_id"])
        self.assertEqual(len(order.payment_line_ids), 2)
        order.draft2open()
        order.open2generated()
        xml = etree.fromstring(base64.b64decode(order.payment_file_id.datas))
        self.assertEqual(xml.xpath("string(//*[local-name()='CtrlSum'])"), "350.00")
        order.generated2uploaded()
        self.assertEqual(order.state, "uploaded")
        self.assertEqual(set(bills.mapped("payment_state")), {"in_payment"})

    def test_asset_from_bill_to_disposal_value(self):
        fixed = self.company_data["default_account_assets"].copy(
            {"account_type": "asset_fixed", "name": "Machines"}
        )
        depreciation = fixed.copy({"name": "Machines, depreciation"})
        expense = self.company_data["default_account_expense"].copy(
            {"account_type": "expense_depreciation", "name": "Depreciation"}
        )
        self.env["account.asset.profile"].with_company(self.company).create(
            {
                "name": "Machines, 5 years",
                "company_id": self.company.id,
                "account_asset_id": fixed.id,
                "account_depreciation_id": depreciation.id,
                "account_expense_depreciation_id": expense.id,
                "journal_id": self.company_data["default_journal_misc"].id,
                "method_time": "year",
                "method_number": 5,
                "method_period": "month",
                "prorata": True,
                "open_asset": True,
            }
        )
        start = self.today.replace(day=1) - relativedelta(months=2)
        bill = self.as_bookkeeper("account.move").create(
            {
                "move_type": "in_invoice",
                "partner_id": self.partner_b.id,
                "invoice_date": start,
                "date": start,
                "invoice_line_ids": [
                    Command.create(
                        {
                            "name": "Lathe",
                            "price_unit": 6000.0,
                            "tax_ids": [],
                            "account_id": fixed.id,
                        }
                    )
                ],
            }
        )
        bill.action_post()
        asset = bill.invoice_line_ids.asset_id
        self.assertEqual((asset.state, asset.purchase_value), ("open", 6000.0))
        last_month = self.today.replace(day=1) - relativedelta(days=1)
        self.as_bookkeeper("account.asset.compute").create(
            {"date_end": last_month}
        ).asset_compute()
        posted = asset.depreciation_line_ids.filtered(
            lambda line: line.type == "depreciate" and line.move_id
        )
        self.assertEqual(len(posted), 2)
        booked = sum(
            self.env["account.move.line"]
            .search(
                [("account_id", "=", depreciation.id), ("parent_state", "=", "posted")]
            )
            .mapped("credit")
        )
        self.assertAlmostEqual(asset.value_residual, 6000.0 - booked, places=2)
        self.assertAlmostEqual(booked, 200.0, delta=5.0)

    def test_reports_add_up(self):
        self.book("out_invoice", 1000.0)
        self.book("in_invoice", 300.0, partner=self.partner_b)
        before = self.company.compute_fiscalyear_dates(self.today)[
            "date_from"
        ] - relativedelta(days=10)
        self.book("out_invoice", 70.0, before)
        profit = self.rows("pan_accounting.mis_instance_pl")
        self.assertEqual(
            (profit["income"], profit["expense"], profit["net"]), (1000.0, 300.0, 700.0)
        )
        balance = self.rows("pan_accounting.mis_instance_bs")
        self.assertEqual((balance["result"], balance["previous"]), (700.0, 70.0))
        self.assertEqual(balance["assets"], 1070.0)
        self.assertEqual(balance["assets"], balance["passiva"])

    def test_every_account_is_on_a_report(self):
        """An account type a report forgets is a balance sheet that does not balance."""
        kinds = {
            value
            for value, _label in self.env["account.account"]
            ._fields["account_type"]
            .selection
            if value != "off_balance"
        }
        reports = (
            self.env.ref("pan_accounting.mis_report_bs"),
            self.env.ref("pan_accounting.mis_report_pl"),
        )
        for report in reports:
            text = " ".join(report.kpi_ids.expression_ids.mapped("name"))
            wanted = (
                kinds
                if report == reports[0]
                else {k for k in kinds if k.startswith(("income", "expense"))}
            )
            self.assertEqual({k for k in wanted if f"'{k}'" not in text}, set())

    def test_fiscal_year_column(self):
        self.company.write({"fiscalyear_last_month": "6", "fiscalyear_last_day": 30})
        report = self.env.ref("pan_accounting.mis_instance_pl").with_company(
            self.company
        )
        column = report.with_context(
            mis_pivot_date=fields.Date.to_date("2026-09-10")
        ).period_ids.filtered(
            lambda period: period.type == "fiscal_year" and period.offset == 0
        )
        self.assertEqual(
            (str(column.date_from), str(column.date_to)), ("2026-07-01", "2027-06-30")
        )

    def test_close_the_month(self):
        last_month = self.today.replace(day=1) - relativedelta(days=1)
        self.bookkeeper.group_ids = [
            Command.link(self.env.ref("account.group_account_manager").id)
        ]
        self.as_bookkeeper("account.update.lock_date").create(
            {"company_id": self.company.id, "fiscalyear_lock_date": last_month}
        ).execute()
        self.assertFalse(self.bookkeeper.has_group("base.group_system"))
        self.assertEqual(self.company.fiscalyear_lock_date, last_month)
        entry = self.book("out_invoice", 10.0, last_month)
        self.assertGreater(entry.date, last_month)

    def test_menu_for_each_role(self):
        def names(user):
            menus = self.env["ir.ui.menu"].with_user(user).load_menus(False)
            return {menu.get("xmlid") for menu in menus.values()}

        invoicing = new_test_user(
            self.env, login="pan_invoicing", groups="account.group_account_invoice"
        )
        daily = {
            "pan_accounting.menu_bank_transactions",
            "pan_accounting.menu_balance_sheet",
            "account_asset_management.account_asset_menu",
            "account_credit_control.credit_control_run_menu",
            "account_payment_batch_oca.account_payment_order_outbound_menu",
            "account_financial_report.menu_general_ledger_wizard",
        }
        self.assertFalse(daily - names(self.bookkeeper))
        self.assertFalse(
            {
                "pan_accounting.menu_balance_sheet",
                "pan_accounting.menu_bank_transactions",
            }
            & names(invoicing)
        )
