# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""The balance sheet, the profit and loss and OCA's trial balance against SQL sums."""

from datetime import date

from freezegun import freeze_time

from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import Form, tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

DAY = date(2024, 9, 10)
REPORTS = ("pan_accounting.mis_instance_bs", "pan_accounting.mis_instance_pl")


@tagged("post_install", "-at_install")
class TestReports(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        # not the calendar year
        cls.company.write({"fiscalyear_last_month": "6", "fiscalyear_last_day": 30})
        cls.other = cls.setup_other_company(name="Second")["company"]
        cls.other.currency_id = cls.company.currency_id
        for day, amount in (
            (date(2022, 8, 1), 1000.0),
            (date(2024, 5, 31), 400.0),
            (date(2024, 7, 1), 50.0),
            (DAY, 7.0),
        ):
            cls.entry(cls.company, day, amount)
        cls.entry(cls.other, DAY, 90.0)

    @classmethod
    def account(cls, company, kind):
        return cls.env["account.account"].search(
            [
                ("company_ids", "in", company.parent_ids[:1].ids),
                ("account_type", "=", kind),
            ],
            limit=1,
        )

    @classmethod
    def entry(cls, company, day, amount, debit="asset_current", credit="income"):
        move = (
            cls.env["account.move"]
            .with_company(company)
            .create(
                {
                    "date": day,
                    "journal_id": cls.env["account.journal"]
                    .search(
                        [
                            ("company_id", "parent_of", company.id),
                            ("type", "=", "general"),
                        ],
                        limit=1,
                    )
                    .id,
                    "company_id": company.id,
                    "line_ids": [
                        Command.create(
                            {
                                "account_id": cls.account(company, debit).id,
                                "debit": amount,
                            }
                        ),
                        Command.create(
                            {
                                "account_id": cls.account(company, credit).id,
                                "credit": amount,
                            }
                        ),
                    ],
                }
            )
        )
        move.action_post()
        return move

    def matrix(self, xmlid, companies, day=DAY):
        self.env.invalidate_all()  # as a new request does: the columns depend on the day
        report = self.env.ref(xmlid).with_context(
            allowed_company_ids=companies.ids, mis_pivot_date=day
        )
        return report, report._compute_matrix()

    def column(self, xmlid, companies, day=DAY, number=0):
        _report, matrix = self.matrix(xmlid, companies, day)
        return {
            row.kpi.name: float(list(row.iter_cells())[number].val or 0.0)
            for row in matrix.iter_rows()
            if not row.account_id and list(row.iter_cells())[number]
        }

    def booked(self, companies, types, since, until):
        self.env.flush_all()
        self.env.cr.execute(
            """SELECT coalesce(sum(l.balance), 0) FROM account_move_line l
                 JOIN account_account a ON a.id = l.account_id
                WHERE l.company_id = ANY(%s) AND l.parent_state = 'posted'
                  AND a.account_type LIKE ANY(%s) AND l.date BETWEEN %s AND %s""",
            (companies.ids, types, since, until),
        )
        return float(self.env.cr.fetchone()[0])

    def check_balance(self, companies, day=DAY, start=date(2024, 7, 1)):
        """Every total of the balance sheet on one day, against the journal items."""
        sheet = self.column("pan_accounting.mis_instance_bs", companies, day)
        first, profit = date(1900, 1, 1), ["income%", "expense%"]
        for name, sign, types, since, until in (
            ("assets", 1, ["asset%"], first, day),
            ("passiva", -1, ["liability%", "equity%", *profit], first, day),
            ("result", -1, profit, start, day),
        ):
            self.assertAlmostEqual(
                sheet[name],
                sign * self.booked(companies, types, since, until),
                2,
                f"{name} on {day}",
            )
        self.assertAlmostEqual(sheet["assets"], sheet["passiva"], 2)
        return sheet

    def test_the_ledgers_open_on_this_fiscal_year(self):
        for name in ("general.ledger", "trial.balance", "journal.ledger", "vat"):
            wizard = self.env[f"{name}.report.wizard"].with_company(self.company)
            with freeze_time("2025-03-04"):
                form = Form(wizard)
            self.assertEqual(
                (form.date_from, form.date_to),
                (date(2024, 7, 1), date(2025, 3, 4)),
                name,
            )

    def test_the_vat_report_is_by_tax_group(self):
        """By tag it leaves out every tax without one. Both show a sale of 100."""
        sale = self.env["account.move"].create(
            {
                "move_type": "out_invoice",
                "partner_id": self.partner_a.id,
                "invoice_date": date(2024, 3, 1),
                "invoice_line_ids": [
                    Command.create(
                        {
                            "name": "Work",
                            "price_unit": 100.0,
                            "tax_ids": self.company_data["default_tax_sale"].ids,
                        }
                    )
                ],
            }
        )
        sale.action_post()
        wizard = Form(self.env["vat.report.wizard"])
        wizard.date_from, wizard.date_to = date(2024, 3, 1), date(2024, 3, 31)
        wizard = wizard.save()
        self.assertEqual(wizard.based_on, "taxgroups")
        values = self.env["report.account_financial_report.vat_report"]
        report = values._get_report_values(wizard.ids, wizard._prepare_report_data())
        self.assertEqual([abs(group["net"]) for group in report["vat_report"]], [100.0])
        self.assertEqual(
            [abs(group["tax"]) for group in report["vat_report"]], [sale.amount_tax]
        )

    def test_fiscal_year_from_july(self):
        sheet = self.check_balance(self.company)
        self.assertEqual((sheet["result"], sheet["previous"]), (57.0, 1400.0))
        profit = self.column("pan_accounting.mis_instance_pl", self.company, number=2)
        self.assertEqual(profit["net"], 57.0)

    def test_result_of_earlier_years_is_allocated(self):
        """The allocation takes the result off its line, in that year and in every later one."""
        self.entry(
            self.company, date(2023, 7, 15), 600.0, "equity_unaffected", "equity"
        )
        sheet = self.check_balance(self.company)
        self.assertEqual((sheet["previous"], sheet["equity"]), (800.0, 600.0))
        self.check_balance(self.company, date(2023, 7, 31), date(2023, 7, 1))
        self.check_balance(self.company, date(2025, 8, 31), date(2025, 7, 1))

    def test_two_companies_add_up(self):
        both = self.company + self.other
        one = self.check_balance(self.company)["assets"]
        self.assertEqual(self.check_balance(both)["assets"], one + 90.0)

    def test_two_currencies_do_not_add_up(self):
        third = self.setup_other_company(
            name="Third", currency_id=self.env.ref("base.CHF").id
        )["company"]
        for xmlid in REPORTS:
            with self.assertRaises(UserError):
                self.matrix(xmlid, self.company + third)

    def test_branch(self):
        """A branch books on its parent's accounts: its reports were empty."""
        self.company.child_ids = [
            Command.create(
                {
                    "name": "Branch",
                    "country_id": self.company.country_id.id,
                }
            )
        ]
        branch = self.company.child_ids
        self.env.user.company_ids += branch
        self.env.cr.precommit.run()
        self.entry(branch, date(2024, 6, 1), 25.0)
        self.entry(branch, DAY, 5.0)
        self.assertEqual(self.check_balance(branch)["assets"], 30.0)
        self.check_balance(self.company + branch)

        cash = self.account(branch, "asset_current")
        wizard = (
            self.env["trial.balance.report.wizard"]
            .with_company(branch)
            .create(
                {
                    "company_id": branch.id,
                    "date_from": date(2024, 7, 1),
                    "date_to": DAY,
                }
            )
        )
        values = self.env[
            "report.account_financial_report.trial_balance"
        ]._get_report_values(wizard.ids, wizard._prepare_report_data())
        row = next(r for r in values["trial_balance"] if r.get("id") == cash.id)
        self.assertEqual((row["initial_balance"], row["ending_balance"]), (25.0, 30.0))

    def test_journal_items_behind_a_figure(self):
        """Clicking a figure opens the items it is made of."""
        self.entry(
            self.company, date(2023, 7, 15), 600.0, "equity_unaffected", "equity"
        )
        checked = 0
        for xmlid in REPORTS:
            report, matrix = self.matrix(xmlid, self.company)
            for row in matrix.iter_rows():
                for cell in row.iter_cells():
                    if not cell or not cell.drilldown_arg or not cell.val:
                        continue
                    action = report.drilldown(cell.drilldown_arg)
                    items = self.env["account.move.line"].search(action["domain"])
                    self.assertAlmostEqual(
                        abs(sum(items.mapped("balance"))), abs(cell.val), 2, row.label
                    )
                    checked += 1
        self.assertGreater(checked, 10)

    def test_aged_balance_on_a_day_in_the_past(self):
        """What was open then, not what is open now, against SQL."""
        invoices = self.env["account.move"]
        for day, amount in ((date(2024, 1, 10), 100.0), (date(2024, 6, 10), 60.0)):
            invoices += self.env["account.move"].create(
                {
                    "move_type": "out_invoice",
                    "partner_id": self.partner_a.id,
                    "invoice_date": day,
                    "invoice_payment_term_id": False,
                    "invoice_date_due": day,
                    "invoice_line_ids": [
                        Command.create(
                            {"name": "Work", "price_unit": amount, "tax_ids": []}
                        )
                    ],
                }
            )
        invoices.action_post()
        receivable = self.partner_a.property_account_receivable_id
        paid = self.entry(self.company, date(2024, 8, 1), 70.0)
        paid.button_draft()
        items = paid.line_ids.filtered("credit")
        items.write({"account_id": receivable.id, "partner_id": self.partner_a.id})
        paid.action_post()
        (items + invoices[0].line_ids.filtered("debit")).reconcile()
        for day, total in ((date(2024, 7, 31), 160.0), (date(2024, 8, 31), 90.0)):
            wizard = self.env["aged.partner.balance.report.wizard"].create(
                {
                    "company_id": self.company.id,
                    "date_at": day,
                    "account_ids": [Command.set(receivable.ids)],
                }
            )
            data = wizard._prepare_report_data()
            values = self.env[
                "report.account_financial_report.aged_partner_balance"
            ]._get_report_values(wizard.ids, {**data, "date_at": str(day)})
            rows = values["aged_partner_balance"]
            self.assertEqual([row["residual"] for row in rows], [total], str(day))
