# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""What goes wrong on an ordinary day: a file deleted and imported again, a wrong date, an
odd budget, a report on paper. Amounts against sums in SQL."""

import base64
import io
import re
from datetime import date

from dateutil.relativedelta import relativedelta
from freezegun import freeze_time
from openpyxl import load_workbook

from odoo import Command, fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import new_test_user, tagged
from odoo.tools.pdf import PdfFileReader

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

from .test_camt import DAY, FIRST, camt, detail, entry, statement


class ByHand(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        eur = cls.env.ref("base.EUR")
        eur.active = True
        cls.company.currency_id = eur
        cls.bank = cls.company_data["default_journal_bank"]
        cls.bank.bank_account_id = cls.env["res.partner.bank"].create(
            {"acc_number": FIRST, "partner_id": cls.company.partner_id.id}
        )
        cls.other = cls.env["res.company"].create({"name": "Second"})
        cls.bookkeeper = cls.make_user("pan_hand", "account.group_account_user")
        cls.reader = cls.make_user("pan_hand_read", "account.group_account_readonly")
        cls.neighbour = cls.make_user(
            "pan_hand_other", "account.group_account_user", cls.other
        )

    @classmethod
    def make_user(cls, login, group, company=None):
        company = company or cls.company
        return new_test_user(
            cls.env,
            login=login,
            groups=f"base.group_user,{group}",
            company_id=company.id,
            company_ids=[Command.set(company.ids)],
        )

    def model(self, name, user=None):
        user = user or self.bookkeeper
        return (
            self.env[name]
            .with_user(user)
            .with_context(allowed_company_ids=user.company_ids.ids)
        )

    def book(self, amount, day=DAY, move_type="out_invoice", **vals):
        move = self.model("account.move").create(
            {
                "move_type": move_type,
                "partner_id": self.partner_a.id,
                "invoice_date": day,
                "invoice_payment_term_id": False,
                "invoice_date_due": day,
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

    def sql(self, query, *params):
        self.env.flush_all()
        self.env.cr.execute(query, params)
        return self.env.cr.fetchall()


@tagged("post_install", "-at_install")
class TestBankByHand(ByHand):
    def load(self, *statements):
        """As outside tests: what is sure is matched during the import"""
        wizard = (
            self.model("account.statement.import")
            .with_context(_test_account_reconcile_oca=True)
            .create(
                {
                    "statement_file": base64.b64encode(camt(*statements).encode()),
                    "statement_filename": "statement.xml",
                }
            )
        )
        result = wizard._import_file()
        return self.model("account.bank.statement").browse(result["statement_ids"])

    def on_bank(self):
        """The bank account in the ledger"""
        return self.sql(
            "SELECT coalesce(sum(balance), 0), count(*) FROM account_move_line WHERE "
            "account_id = %s AND parent_state = 'posted'",
            self.bank.default_account_id.id,
        )[0]

    def test_deleted_and_imported_again(self):
        file = statement(
            FIRST,
            "A",
            0,
            7.5,
            entry(10, detail(text="one")),
            entry(-2.5, detail(text="two")),
        )
        first = self.load(file)
        self.assertEqual(tuple(map(float, self.on_bank())), (7.5, 2))
        with self.assertRaises(UserError), self.env.cr.savepoint():
            self.load(file)
        lines = first.line_ids
        first.unlink()
        lines.unlink()
        self.assertEqual(tuple(map(float, self.on_bank())), (0, 0))
        again = self.load(file)
        self.assertEqual(sorted(again.line_ids.mapped("amount")), [-2.5, 10.0])
        self.assertEqual(tuple(map(float, self.on_bank())), (7.5, 2))
        self.assertTrue(again.is_valid and again.is_complete)

    def test_reconciled_deleted_and_imported_again(self):
        invoice = self.book(100)
        file = statement(FIRST, "A", 0, 100, entry(100, detail(text=invoice.name)))
        lines = self.load(file).line_ids
        self.assertEqual(invoice.payment_state, "paid")
        lines.statement_id.unlink()
        lines.unlink()
        self.env.invalidate_all()
        self.assertEqual(
            (invoice.payment_state, invoice.amount_residual), ("not_paid", 100.0)
        )
        again = self.load(file)
        self.env.invalidate_all()
        self.assertEqual(len(again.line_ids), 1)
        self.assertEqual(
            (invoice.payment_state, invoice.amount_residual), ("paid", 0.0)
        )
        self.assertEqual(tuple(map(float, self.on_bank())), (100, 1))

    def test_a_statement_is_missing(self):
        """The third file before the second"""

        def file(name, start, amount, day):
            one = statement(
                FIRST,
                name,
                start,
                start + amount,
                entry(amount, detail(text=name), day=day),
            )
            return one.replace(
                f"<Dt><Dt>{DAY}</Dt></Dt></Bal>", f"<Dt><Dt>{day}</Dt></Dt></Bal>"
            )

        first = self.load(file("one", 0, 10, "2024-09-10"))
        third = self.load(file("three", 30, 5, "2024-09-12"))
        self.assertTrue(first.is_valid)
        self.assertFalse(third.is_valid)
        self.assertIn("starting balance", third.problem_description)
        second = self.load(file("two", 10, 20, "2024-09-11"))
        self.env.invalidate_all()
        self.assertTrue(second.is_valid)
        self.assertTrue(third.is_valid)
        self.assertEqual(float(self.on_bank()[0]), 35.0)

    def test_payment_registered_before_the_file(self):
        invoice = self.book(100)
        method = self.bank.inbound_payment_method_line_ids[:1]
        method.payment_account_id = self.env["account.account"].create(
            {
                "name": "Receipts on their way",
                "code": "PANWAY",
                "account_type": "asset_current",
                "reconcile": True,
            }
        )
        payment = (
            self.model("account.payment.register")
            .with_context(active_model="account.move", active_ids=invoice.ids)
            .create(
                {
                    "journal_id": self.bank.id,
                    "payment_date": DAY,
                    "payment_method_line_id": method.id,
                }
            )
            ._create_payments()
        )
        self.assertEqual(invoice.payment_state, "in_payment")
        line = self.load(
            statement(FIRST, "A", 0, 100, entry(100, detail(text=invoice.name)))
        ).line_ids
        if not line.is_reconciled:
            self.assertTrue(line.can_reconcile, line.reconcile_data_info)
            line.reconcile_bank_line()
        self.env.invalidate_all()
        self.assertEqual(invoice.payment_state, "paid")
        self.assertTrue(payment.is_matched)
        self.assertEqual(float(self.on_bank()[0]), 100.0)
        owed, way = (
            float(
                self.sql(
                    "SELECT coalesce(sum(balance), 0) FROM account_move_line WHERE "
                    "account_id = %s AND parent_state = 'posted'",
                    account.id,
                )[0][0]
            )
            for account in (
                self.partner_a.property_account_receivable_id,
                method.payment_account_id,
            )
        )
        self.assertEqual((owed, way), (0.0, 0.0))

    def test_early_payment_discount(self):
        """1000 with 2% within ten days: 980 on the bank, 20 on the discount account"""
        term = self.env["account.payment.term"].create(
            {
                "name": "2/10",
                "company_id": self.company.id,
                "early_discount": True,
                "discount_percentage": 2,
                "discount_days": 10,
                "line_ids": [
                    Command.create(
                        {"value": "percent", "value_amount": 100, "nb_days": 30}
                    )
                ],
            }
        )
        discount = self.company.account_journal_early_pay_discount_loss_account_id
        self.assertTrue(discount)
        invoice = self.book(1000, invoice_payment_term_id=term.id)
        line = self.load(
            statement(FIRST, "A", 0, 980, entry(980, detail(text=invoice.name)))
        ).line_ids
        if not line.is_reconciled:
            self.assertTrue(line.can_reconcile, line.reconcile_data_info)
            line.reconcile_bank_line()
        self.env.invalidate_all()
        self.assertEqual(invoice.payment_state, "paid")
        self.assertEqual(
            [
                (account, float(balance))
                for account, balance in self.sql(
                    "SELECT account_id, balance FROM account_move_line WHERE move_id = "
                    "%s ORDER BY balance DESC",
                    line.move_id.id,
                )
            ],
            [
                (self.bank.default_account_id.id, 980.0),
                (discount.id, 20.0),
                (self.partner_a.property_account_receivable_id.id, -1000.0),
            ],
        )

    def test_not_for_another_company(self):
        lines = self.load(
            statement(FIRST, "A", 0, 10, entry(10, detail(text="one")))
        ).line_ids
        domain = [("journal_id", "=", self.bank.id)]
        for name in ("account.bank.statement", "account.bank.statement.line"):
            self.assertTrue(self.model(name).search_count(domain))
            self.assertFalse(self.model(name, self.neighbour).search_count([]))
        with self.assertRaises(AccessError):
            lines.with_user(self.neighbour).read(["amount"])
        with self.assertRaises(AccessError):
            lines.statement_id.with_user(self.neighbour).read(["name"])


@tagged("post_install", "-at_install")
class TestFollowUpNextYear(ByHand):
    def test_run_with_a_date_next_year(self):
        self.company._pan_set_follow_up()
        self.company.credit_policy_id.level_ids.channel = "letter"
        today = fields.Date.context_today(self.company)
        self.book(100, today - relativedelta(days=15))

        def run(day):
            made = self.model("credit.control.run").create({"date": day})
            made.generate_credit_lines()
            return made

        wrong = run(today + relativedelta(years=1))
        self.assertEqual(len(wrong.line_ids), 1)
        with self.assertRaisesRegex(UserError, "more recent"), self.env.cr.savepoint():
            run(today)
        wrong.unlink()
        right = run(today)
        self.assertEqual((right.line_ids.level, right.line_ids.balance_due), (1, 100.0))
        right.set_to_ready_lines()
        right.run_channel_action()
        self.assertEqual(right.line_ids.state, "sent")
        with self.assertRaises(UserError), self.env.cr.savepoint():
            right.unlink()
        self.assertTrue(right.exists().line_ids)


@tagged("post_install", "-at_install")
class TestBudgetByHand(ByHand):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.expense = cls.company_data["default_account_expense"]
        cls.position = cls.env["account.budget.post"].create(
            {
                "name": "Costs",
                "company_id": cls.company.id,
                "account_ids": [Command.set(cls.expense.ids)],
            }
        )

    def budget(self, amount, start, end):
        return self.model("crossovered.budget").create(
            {
                "name": "Budget",
                "date_from": start,
                "date_to": end,
                "company_id": self.company.id,
                "crossovered_budget_line_ids": [
                    Command.create(
                        {
                            "general_budget_id": self.position.id,
                            "date_from": start,
                            "date_to": end,
                            "planned_amount": amount,
                        }
                    )
                ],
            }
        )

    def figures(self, budget):
        self.env.invalidate_all()
        line = budget.crossovered_budget_line_ids
        return line.practical_amount, line.theoretical_amount, line.percentage

    def test_odd_budgets(self):
        self.book(300, "2024-03-01", "in_invoice", ref="1", date="2024-03-01")
        year = date(2024, 1, 1), date(2024, 12, 31)
        with freeze_time("2024-03-01"):
            booked, _planned, percentage = self.figures(self.budget(0, *year))
            self.assertEqual((booked, percentage), (-300.0, 0.0))
            day = date(2024, 3, 1)
            self.assertEqual(self.figures(self.budget(-100, day, day))[0], -300.0)
            booked, _planned, _percentage = self.figures(self.budget(-100, *year[::-1]))
            self.assertEqual(booked, 0.0)
            first = self.budget(-1000, *year)
            copy = first.copy()
            self.assertEqual(self.figures(copy)[0], -300.0)
            self.assertEqual(
                sum(copy.crossovered_budget_line_ids.mapped("planned_amount")), -1000.0
            )
            first.unlink()
            self.assertEqual(self.figures(copy)[0], -300.0)
        for later in ("2023-06-01", "2025-06-01"):
            with freeze_time(later):
                self.figures(copy)

    def test_who_sees_it(self):
        budget = self.budget(-1000, "2024-01-01", "2024-12-31")
        line = budget.crossovered_budget_line_ids
        for name in ("crossovered.budget", "crossovered.budget.lines"):
            self.assertFalse(self.model(name, self.neighbour).search_count([]))
        with self.assertRaises(AccessError):
            line.with_user(self.neighbour).read(["planned_amount"])
        self.assertEqual(line.with_user(self.reader).planned_amount, -1000.0)
        with self.assertRaises(AccessError):
            line.with_user(self.reader).write({"planned_amount": 0})


@tagged("post_install", "-at_install")
class TestReportsOnPaper(ByHand):
    def setUp(self):
        super().setUp()
        # no server answers in a test: the text is what counts, not the style
        self.env["ir.config_parameter"].set_param("report.url", "http://127.0.0.1:9")
        for amount, day, move_type in (
            (1234.56, "2024-02-01", "out_invoice"),
            (300.4, "2024-03-01", "in_invoice"),
            (70.07, "2023-11-01", "out_invoice"),
        ):
            self.book(amount, day, move_type, ref=day)

    def wizard(self, name, **vals):
        vals = {"company_id": self.company.id, "target_move": "posted", **vals}
        return self.model(name, self.reader).create(vals)

    def ledgers(self):
        owed = self.env["account.account"].search(
            [
                ("company_ids", "in", self.company.ids),
                ("account_type", "in", ("asset_receivable", "liability_payable")),
            ]
        )
        year = {"date_from": "2024-01-01", "date_to": "2024-12-31"}
        return {
            "general": self.wizard("general.ledger.report.wizard", **year),
            "trial": self.wizard("trial.balance.report.wizard", **year),
            "open": self.wizard(
                "open.items.report.wizard",
                date_at="2024-12-31",
                account_ids=[Command.set(owed.ids)],
            ),
        }

    def made(self, wizard, kind):
        """The file, as the button in the screen gives it to who may only read"""
        action = wizard._export(kind)
        report = (
            self.env["ir.actions.report"]
            .with_user(self.reader)
            .with_context(
                **{
                    **action["context"],
                    "allowed_company_ids": self.company.ids,
                    "force_report_rendering": True,
                }
            )
        )
        name = action["report_name"]
        if kind == "xlsx":
            return report._render_xlsx(name, wizard.ids, data=action["data"])[0]
        return report._render_qweb_pdf(name, wizard.ids, data=action["data"])[0]

    def text(self, content):
        self.assertTrue(content.startswith(b"%PDF"))
        pages = PdfFileReader(io.BytesIO(content)).pages
        return " ".join(" ".join(page.extract_text() for page in pages).split())

    def cells(self, content):
        book = load_workbook(io.BytesIO(content))
        return [cell for sheet in book for row in sheet.values for cell in row if cell]

    def test_ledgers(self):
        """The totals of the journal items are on the paper and in the sheet"""
        ((debit, credit),) = self.sql(
            "SELECT sum(debit), sum(credit) FROM account_move_line WHERE company_id = %s "
            "AND parent_state = 'posted' AND date BETWEEN '2024-01-01' AND '2024-12-31'",
            self.company.id,
        )
        self.assertEqual(debit, credit)
        columns = {
            "general": ("Date", "Entry", "Partner", "Debit", "Credit", "Cumul"),
            "trial": ("Code", "Account", "Initial", "Debit", "Credit", "Ending"),
            "open": ("Date", "Partner", "Due", "Original", "Residual"),
        }
        amounts = {
            "general": ("1,234.56", "300.40"),
            "trial": ("1,234.56", "300.40"),
            "open": ("1,234.56", "300.40", "70.07"),
        }
        for name, wizard in self.ledgers().items():
            with self.subTest(report=name):
                text = self.text(self.made(wizard, "qweb-pdf"))
                for word in (*columns[name], *amounts[name]):
                    self.assertIn(word.lower(), text.lower())
                cells = self.cells(self.made(wizard, "xlsx"))
                numbers = [abs(round(c, 2)) for c in cells if isinstance(c, float)]
                for amount in amounts[name]:
                    self.assertIn(float(amount.replace(",", "")), numbers)
        data = self.ledgers()["trial"]._prepare_report_data()
        values = (
            self.env["report.account_financial_report.trial_balance"]
            .with_user(self.reader)
            .with_company(self.company)
            ._get_report_values(self.ledgers()["trial"].ids, data)
        )
        rows = values["trial_balance"]
        self.assertAlmostEqual(sum(row["debit"] for row in rows), float(debit), 2)
        self.assertAlmostEqual(sum(row["credit"] for row in rows), float(credit), 2)
        self.assertAlmostEqual(sum(row["ending_balance"] for row in rows), 0, 2)

    def test_balance_sheet_and_profit_and_loss(self):
        ((net,),) = self.sql(
            "SELECT -sum(balance) FROM account_move_line l JOIN account_account a ON "
            "a.id = l.account_id WHERE company_id = %s AND parent_state = 'posted' AND "
            "l.date BETWEEN '2024-01-01' AND '2024-12-31' AND (account_type LIKE "
            "'income%%' OR account_type LIKE 'expense%%')",
            self.company.id,
        )
        self.assertAlmostEqual(float(net), 934.16, 2)
        for xmlid in (
            "pan_accounting.mis_instance_bs",
            "pan_accounting.mis_instance_pl",
        ):
            with self.subTest(report=xmlid):
                report = (
                    self.env.ref(xmlid)
                    .with_user(self.reader)
                    .with_context(
                        allowed_company_ids=self.company.ids,
                        mis_pivot_date=date(2024, 12, 31),
                        force_report_rendering=True,
                    )
                )
                files = {}
                for kind, action in (
                    ("pdf", report.print_pdf()),
                    ("xlsx", report.export_xls()),
                ):
                    render = self.env["ir.actions.report"].with_env(report.env)
                    files[kind] = getattr(
                        render, "_render_xlsx" if kind == "xlsx" else "_render_qweb_pdf"
                    )(action["report_name"], report.ids, data=action.get("data"))[0]
                digits = re.sub(r"[^\d]", "", self.text(files["pdf"]))
                self.assertIn("934", digits)
                self.assertTrue(
                    [
                        cell
                        for cell in self.cells(files["xlsx"])
                        if isinstance(cell, float) and abs(cell - 934.16) < 0.005
                    ]
                )
