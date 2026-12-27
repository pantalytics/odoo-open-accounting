# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""The cash flow statement and the executive summary against SQL sums."""

from datetime import date
from random import Random
from runpy import run_path

from freezegun import freeze_time

from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import new_test_user, tagged
from odoo.tools.misc import file_path

from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.addons.pan_accounting_statements import hooks

DAY = date(2026, 5, 10)
TYPES = (
    "asset_receivable asset_cash asset_current asset_prepayments asset_fixed "
    "asset_non_current liability_payable liability_credit_card liability_current "
    "liability_non_current equity equity_unaffected income income_other expense "
    "expense_direct_cost expense_depreciation expense_other"
).split()


@tagged("post_install", "-at_install")
@freeze_time(DAY)
class TestStatements(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        # the fiscal year is not the calendar year
        cls.company.write({"fiscalyear_last_month": "6", "fiscalyear_last_day": 30})
        cls.accounts = cls.make_accounts(cls.company)

    @classmethod
    def make_accounts(cls, company):
        Account = cls.env["account.account"].with_company(company)
        accounts = {}
        for number, kind in enumerate(TYPES):
            unaffected = kind == "equity_unaffected"
            accounts[kind] = (
                unaffected
                and Account.search(
                    [
                        *Account._check_company_domain(company),
                        ("account_type", "=", kind),
                    ],
                    limit=1,
                )
            ) or Account.create(
                {"name": kind, "code": f"T{number:04}", "account_type": kind}
            )
        return accounts

    def entry(self, day, *lines, company=None):
        """lines: (account, amount)"""
        move = (
            self.env["account.move"]
            .with_company(company or self.company)
            .create(
                {
                    "date": day,
                    "line_ids": [
                        Command.create({"account_id": account.id, "balance": amount})
                        for account, amount in lines
                    ],
                }
            )
        )
        move.action_post()
        return move

    def column(self, key, number=0, companies=None, day=DAY):
        self.env.invalidate_all()
        report = self.env.ref(
            f"pan_accounting_statements.mis_instance_{key}"
        ).with_context(
            allowed_company_ids=(companies or self.company).ids, mis_pivot_date=day
        )
        return {
            row.kpi.name: float(list(row.iter_cells())[number].val or 0.0)
            for row in report._compute_matrix().iter_rows()
            if not row.account_id and list(row.iter_cells())[number]
        }

    def booked(self, kinds, since, until, companies=None):
        self.env.flush_all()
        self.env.cr.execute(
            """SELECT coalesce(sum(l.balance), 0) FROM account_move_line l
                 JOIN account_account a ON a.id = l.account_id
                WHERE l.company_id = ANY(%s) AND l.parent_state = 'posted'
                  AND a.account_type = ANY(%s) AND l.date BETWEEN %s AND %s""",
            ((companies or self.company).ids, kinds.split(), since, until),
        )
        return float(self.env.cr.fetchone()[0])

    # ---------------------------------------------------------------------------------

    def test_a_year_by_hand(self):
        """A van on a loan, a sale that is paid for a part, and its costs"""
        of = self.accounts
        cash = of["asset_cash"]
        self.entry("2025-06-30", (cash, 1000), (of["equity"], -1000))
        self.entry("2025-07-01", (cash, 5000), (of["liability_non_current"], -5000))
        self.entry("2025-07-02", (of["asset_fixed"], 6000), (cash, -6000))
        self.entry("2025-08-01", (of["asset_receivable"], 3000), (of["income"], -3000))
        self.entry("2025-08-20", (cash, 1800), (of["asset_receivable"], -1800))
        self.entry("2025-09-01", (of["expense"], 700), (of["liability_payable"], -700))
        self.entry("2025-09-20", (of["liability_payable"], 200), (cash, -200))
        self.entry(
            "2026-04-30",
            (of["expense_depreciation"], 500),
            (of["asset_fixed"], -500),
        )
        self.entry("2026-05-01", (of["liability_non_current"], 400), (cash, -400))
        flow = self.column("cash_flow", 2)
        self.assertEqual(
            flow,
            {
                "result": 1800,
                "depreciation": 500,
                "value_changes": 0,
                "receivables": -1200,
                "payables": 500,
                "current": 0,
                "operating": 1600,
                "fixed": -5500,
                "written_off": -500,
                "investing": -6000,
                "loans": 4600,
                "equity": 0,
                "financing": 4600,
                "net": 200,
                "opening": 1000,
                "closing": 1200,
            },
        )
        month = self.column("cash_flow", 0)
        self.assertEqual(
            (month["opening"], month["loans"], month["closing"]), (1600, -400, 1200)
        )
        summary = self.column("summary", 2)
        for name, amount in {
            "income": 3000,
            "gross": 3000,
            "net": 1800,
            "gross_margin": 1,
            "net_margin": 0.6,
            "assets": 1200 + 1200 + 5500,
            "roi": 1800 / 7900,
            "debtor_days": 1200 / 3000 * 365,
            "creditor_days": 500 / 700 * 365,
            "current_ratio": 2400 / 500,
        }.items():
            self.assertAlmostEqual(summary[name], amount, 4, name)

    def test_the_tag_goes_before_the_type(self):
        """A loan's part of the coming year is a current liability, and still financing"""
        of = self.accounts
        short = of["liability_current"]
        self.entry("2026-05-02", (of["asset_cash"], 900), (short, -900))
        self.assertEqual(self.column("cash_flow")["operating"], 900)
        tags = [
            self.env.ref(f"account.account_tag_{name}")
            for name in ("financing", "investing", "operating")
        ]
        short.tag_ids = tags[0]
        flow = self.column("cash_flow")
        self.assertEqual((flow["operating"], flow["financing"]), (0, 900))
        # With more than one tag an amount still counts once
        for tag, name in ((tags[1], "investing"), (tags[2], "operating")):
            short.tag_ids += tag
            flow = self.column("cash_flow")
            self.assertEqual((flow[name], flow["net"]), (900, 900))

    def value_only(self, day, *lines):
        move = self.entry(day, *lines)
        move.line_ids._pan_set_no_cash()
        return move

    def test_a_change_in_value_moves_no_cash(self):
        """A building worth more, over the reserves and over the profit, and a machine
        worth less: the cash of the month is that of the machine that was bought"""
        of = self.accounts
        self.entry("2026-05-01", (of["asset_fixed"], 300), (of["asset_cash"], -300))
        self.value_only("2026-05-02", (of["asset_fixed"], 1000), (of["equity"], -1000))
        self.value_only(
            "2026-05-03", (of["asset_fixed"], 70), (of["income_other"], -70)
        )
        for kind, amount in (("expense", 50), ("expense_depreciation", 20)):
            self.value_only(
                "2026-05-04", (of[kind], amount), (of["asset_fixed"], -amount)
            )
        flow = self.column("cash_flow")
        self.assertEqual(
            {name: amount for name, amount in flow.items() if amount},
            # 70 more, 70 less
            {
                "fixed": -300,
                "investing": -300,
                "net": -300,
                "closing": -300,
            },
        )
        self.value_only("2026-05-05", (of["expense"], 9), (of["asset_fixed"], -9))
        # Paid after all: an entry as any other
        paid = self.value_only(
            "2026-05-06", (of["asset_fixed"], 40), (of["asset_cash"], -40)
        )
        self.assertFalse(any(paid.line_ids.mapped("pan_no_cash")))
        flow = self.column("cash_flow")
        self.assertEqual((flow["result"], flow["value_changes"]), (-9, 9))
        self.assertEqual(
            (flow["operating"], flow["investing"], flow["financing"]), (0, -340, 0)
        )
        # The profit is that of the profit and loss
        self.assertEqual(self.column("summary")["net"], -9)

    def test_a_change_in_value_reversed_or_copied(self):
        of = self.accounts
        move = self.value_only("2026-05-02", (of["asset_fixed"], 9), (of["equity"], -9))
        back = move._reverse_moves([{"date": "2026-05-03"}], cancel=True)
        self.assertEqual(back.line_ids.mapped("pan_no_cash"), [True, True])
        self.assertFalse(any(move.copy().line_ids.mapped("pan_no_cash")))
        self.assertFalse(any(self.column("cash_flow").values()))

    def test_items_behind_an_amount(self):
        of = self.accounts
        self.entry("2026-05-01", (of["asset_fixed"], 300), (of["asset_cash"], -300))
        self.value_only("2026-05-02", (of["asset_fixed"], 9), (of["equity"], -9))
        report = self.env.ref(
            "pan_accounting_statements.mis_instance_cash_flow"
        ).with_context(allowed_company_ids=self.company.ids, mis_pivot_date=DAY)
        row = report.report_id.kpi_ids.filtered(lambda kpi: kpi.name == "fixed")
        action = report.drilldown(
            {
                "period_id": report.period_ids[0].id,
                "expr": row.expression,
                "kpi_id": row.id,
            }
        )
        items = self.env["account.move.line"].search(action["domain"])
        self.assertEqual(sum(items.mapped("balance")), 300)

    # --- An upgrade ------------------------------------------------------------------

    def before(self):
        """The rows as the version before had them"""
        report = self.env.ref("pan_accounting_statements.mis_report_cash_flow")
        rows = {row.name: row for row in report.kpi_ids}
        new = {name: row.expression for name, row in rows.items()}
        rows.pop("value_changes").unlink()
        for row in rows.values():
            row.expression = row.expression.replace(
                "[('pan_no_cash', '=', False)]", ""
            ).replace(" + value_changes", "")
        return report, rows, new

    def migrate(self):
        self.env.flush_all()
        path = "pan_accounting_statements/migrations/19.0.1.1.0/post-migrate.py"
        run_path(file_path(path))["migrate"](self.env.cr, "19.0.1.0.0")
        self.env.invalidate_all()

    def test_upgrade(self):
        report, _rows, new = self.before()
        self.migrate()
        self.assertEqual({row.name: row.expression for row in report.kpi_ids}, new)
        row = self.env.ref(
            "pan_accounting_statements.mis_report_cash_flow_value_changes"
        )
        self.assertEqual((row.report_id, row.sequence), (report, 25))
        # Twice does nothing
        self.migrate()
        self.assertEqual(len(report.kpi_ids), len(new))

    def test_upgrade_leaves_what_somebody_changed(self):
        report, rows, _new = self.before()
        rows["fixed"].description = "Machines"
        with self.cr.savepoint(flush=False) as savepoint:
            self.migrate()
            self.assertIn("pan_no_cash", rows["fixed"].expression)
            self.assertEqual(rows["fixed"].description, "Machines")
            savepoint.rollback()
        self.env.invalidate_all()
        for change in (
            lambda: rows["current"].write({"expression": "-balp[1%]"}),
            lambda: rows["loans"].unlink(),
        ):
            with self.cr.savepoint(flush=False) as savepoint:
                change()
                self.env.flush_all()
                left = {row.id: row.expression for row in report.kpi_ids}
                self.migrate()
                self.assertEqual(
                    {row.id: row.expression for row in report.kpi_ids}, left
                )
                savepoint.rollback()
            self.env.invalidate_all()

    def test_random_books(self):
        """Whatever is booked: opening plus change is closing, in every column"""
        random, accounts = Random(3), list(self.accounts.values())
        tags = [
            self.env.ref(f"account.account_tag_{name}")
            for name in ("operating", "investing", "financing")
        ]
        for kind in ("asset_current", "liability_current", "asset_non_current"):
            self.accounts[kind].tag_ids = random.choice(tags)
        for _number in range(150):
            debit, credit = random.sample(accounts, 2)
            amount = random.randint(1, 10**6) / 100
            day = date.fromordinal(DAY.toordinal() - random.randint(0, 900))
            move = self.entry(day, (debit, amount), (credit, -amount))
            if random.random() < 0.3:
                move.line_ids._pan_set_no_cash()
        first, profit = date(1900, 1, 1), " ".join(TYPES[12:])
        for number, since, until in (
            (0, date(2026, 5, 1), date(2026, 5, 31)),
            (1, date(2026, 4, 1), date(2026, 4, 30)),
            (2, date(2025, 7, 1), date(2026, 6, 30)),
            (3, date(2024, 7, 1), date(2025, 6, 30)),
        ):
            flow = self.column("cash_flow", number)
            self.assertAlmostEqual(flow["opening"] + flow["net"], flow["closing"], 2)
            self.assertAlmostEqual(
                flow["net"], self.booked("asset_cash", since, until), 2
            )
            self.assertAlmostEqual(
                flow["closing"], self.booked("asset_cash", first, until), 2
            )
            summary = self.column("summary", number)
            self.assertAlmostEqual(
                summary["net"], -self.booked(profit, since, until), 2
            )
            self.assertAlmostEqual(
                summary["assets"], self.booked(" ".join(TYPES[:6]), first, until), 2
            )

    def test_empty_books(self):
        for key in ("cash_flow", "summary"):
            for number in range(4):
                self.assertFalse(any(self.column(key, number).values()))

    def test_companies(self):
        """Two companies add up, a branch counts, and two currencies are refused"""
        other = self.setup_other_company(name="Second")["company"]
        branch = self.env["res.company"].create(
            {"name": "Branch", "parent_id": self.company.id}
        )
        self.cr.precommit.run()
        self.env.user.company_ids += other + branch
        self.env = self.env(
            context={
                **self.env.context,
                "allowed_company_ids": (self.company + other + branch).ids,
            }
        )
        of = self.accounts
        self.entry("2026-05-02", (of["asset_cash"], 100), (of["income"], -100))
        self.entry(
            "2026-05-02", (of["asset_cash"], 7), (of["income"], -7), company=branch
        )
        theirs = self.make_accounts(other)
        self.entry(
            "2026-05-02",
            (theirs["asset_cash"], 40),
            (theirs["equity"], -40),
            company=other,
        )
        if other.currency_id != self.company.currency_id:
            with self.assertRaisesRegex(UserError, "different currencies"):
                self.column("cash_flow", companies=self.company + other)
            other.currency_id = self.company.currency_id
        flow = self.column("cash_flow", companies=self.company + branch + other)
        self.assertEqual(
            (flow["result"], flow["equity"], flow["closing"]), (107, 40, 147)
        )
        self.assertEqual(self.column("cash_flow", companies=branch)["closing"], 7)

    def test_reader(self):
        reader = new_test_user(
            self.env,
            "statement_reader",
            "account.group_account_readonly",
            company_id=self.company.id,
        )
        self.env = self.env(user=reader.id)
        self.assertEqual(self.column("cash_flow")["net"], 0)

    def test_uninstall_keeps_what_is_used(self):
        """A copy of the user keeps the report with its rows; the other one goes"""
        ours = self.env.ref("pan_accounting_statements.mis_instance_cash_flow")
        ours.copy()
        Data = self.env["ir.model.data"]
        module = ("module", "=", "pan_accounting_statements")
        hooks.uninstall_hook(self.env)
        kept = Data.search([module, ("model", "=", "mis.report")])
        self.assertNotIn(ours.report_id.id, kept.mapped("res_id"))
        self.assertEqual(len(kept), 1)
        rows = Data.search([module, ("model", "=", "mis.report.kpi")]).mapped("res_id")
        self.assertFalse(set(rows) & set(ours.report_id.kpi_ids.ids))
        self.assertTrue(rows)

    def test_uninstall_keeps_a_part_of_another_report(self):
        summary = self.env.ref("pan_accounting_statements.mis_instance_summary")
        ours = summary.report_id
        self.env["mis.report"].create(
            {
                "name": "Mine",
                "subreport_ids": [
                    Command.create({"name": "ex", "subreport_id": ours.id})
                ],
            }
        )
        hooks.uninstall_hook(self.env)
        kept = self.env["ir.model.data"].search(
            [
                ("module", "=", "pan_accounting_statements"),
                ("model", "=", "mis.report.kpi"),
                ("res_id", "in", ours.kpi_ids.ids),
            ]
        )
        self.assertFalse(kept)

    def test_depreciation_by_account(self):
        """Under fixed assets each account says what it says itself"""
        Account = self.env["account.account"].with_company(self.company)
        machines, cars, less = Account.create(
            [
                {"name": name, "code": code, "account_type": "asset_fixed"}
                for name, code in (("M", "T901"), ("C", "T902"), ("D", "T903"))
            ]
        )
        cash, cost = self.accounts["asset_cash"], self.accounts["expense_depreciation"]
        self.entry("2026-05-01", (machines, 1000), (cars, 2000), (cash, -3000))
        self.entry("2026-05-02", (cost, 300), (less, -300))
        report = self.env.ref(
            "pan_accounting_statements.mis_instance_cash_flow"
        ).with_context(allowed_company_ids=self.company.ids, mis_pivot_date=DAY)
        found = {}
        for row in report._compute_matrix().iter_rows():
            if row.kpi.name == "fixed":
                found[row.account_id or 0] = next(iter(row.iter_cells())).val
        self.assertEqual(
            found, {0: -2700, machines.id: -1000, cars.id: -2000, less.id: 300}
        )
        self.assertEqual(self.column("cash_flow")["investing"], -3000)
