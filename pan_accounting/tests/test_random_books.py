# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""Three years of random books, and every report against the journal items in SQL.

The books have what makes reports go wrong: another currency, refunds, payments in parts,
drafts and cancelled entries, items on the first and last day of a period, results that
were never allocated, analytic parts, and a second company that must not count."""

import calendar
import io
import random
from collections import defaultdict
from datetime import date, timedelta

import openpyxl

from odoo import Command
from odoo.tests import tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

SEEDS = (1, 2)
YEARS = (2023, 2024, 2025)
PROFIT = ("income%", "expense%")


@tagged("post_install", "-at_install")
class TestRandomBooks(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        cls.other = cls.setup_other_company(name="Second")
        cls.foreign = cls.setup_other_currency(
            "EUR", rates=[("2023-01-01", 2.0), ("2024-06-01", 3.0), ("2025-02-01", 1.7)]
        )
        plan = cls.env["account.analytic.plan"].create({"name": "Projects"})
        cls.projects = cls.env["account.analytic.account"].create(
            [{"name": name, "plan_id": plan.id} for name in ("One", "Two", "Three")]
        )
        Account = cls.env["account.account"]
        types = [t for t, _label in Account._fields["account_type"].selection]
        cls.accounts = Account.create(
            [
                {
                    "name": f"Random {kind}",
                    "code": f"R{number:05d}",
                    "account_type": kind,
                    "reconcile": kind in ("asset_receivable", "liability_payable"),
                }
                for number, kind in enumerate(types)
                if kind not in ("off_balance", "equity_unaffected")
            ]
        )
        cls.accounts += cls.company.get_unaffected_earnings_account()

    def day(self, rng):
        year, month = rng.choice(YEARS), rng.randint(1, 12)
        last = calendar.monthrange(year, month)[1]
        return date(year, month, rng.choice((1, last, rng.randint(1, last))))

    def fill(self, rng):
        analytic = [
            False,
            {str(self.projects[0].id): 100.0},
            {str(self.projects[0].id): 33.33, str(self.projects[1].id): 66.67},
        ]
        Move = self.env["account.move"]
        entries = []
        for _n in range(60):
            left, lines = 0.0, []
            for account in rng.sample(list(self.accounts), rng.randint(1, 4)):
                amount = round(rng.uniform(-900, 900), 2)
                left -= amount
                lines.append((account, amount))
            lines.append((rng.choice(self.accounts), round(left, 2)))
            entries.append(
                {
                    "date": self.day(rng),
                    "line_ids": [
                        Command.create(
                            {
                                "account_id": account.id,
                                "balance": amount,
                                "partner_id": rng.choice(
                                    (self.partner_a.id, self.partner_b.id)
                                ),
                                "analytic_distribution": rng.choice(analytic),
                            }
                        )
                        for account, amount in lines
                    ],
                }
            )
        for _n in range(50):
            kind = rng.choice(("out_invoice", "out_refund", "in_invoice", "in_refund"))
            side = "sale" if kind.startswith("out") else "purchase"
            day = self.day(rng)
            entries.append(
                {
                    "move_type": kind,
                    "partner_id": rng.choice((self.partner_a.id, self.partner_b.id)),
                    "invoice_date": day,
                    "date": day,
                    "currency_id": rng.choice(
                        (self.company.currency_id.id, self.foreign.id)
                    ),
                    "invoice_line_ids": [
                        Command.create(
                            {
                                "name": "Work",
                                "price_unit": round(rng.uniform(1, 700), 2),
                                "quantity": rng.randint(1, 3),
                                "analytic_distribution": rng.choice(analytic),
                                "tax_ids": self.company_data[f"default_tax_{side}"].ids,
                            }
                        )
                        for _i in range(rng.randint(1, 3))
                    ],
                }
            )
        moves = Move.create(entries)
        posted = moves.filtered(lambda _move: rng.random() < 0.9)
        posted.action_post()
        (moves - posted)[:3].button_cancel()
        # The planner knows nothing of what is new in a transaction
        self.env.flush_all()
        self.env.cr.execute("ANALYZE account_move, account_move_line, account_payment")
        for move in posted.filtered(lambda m: m.is_invoice()):
            chance = rng.random()
            if chance < 0.3:
                continue
            part = 1.0 if chance < 0.6 else rng.uniform(0.1, 0.9)
            self.env["account.payment.register"].with_context(
                active_model="account.move", active_ids=move.ids
            ).create(
                {
                    "payment_date": move.date + timedelta(days=rng.randint(0, 200)),
                    "amount": round(move.amount_residual * part, 2) or 0.01,
                }
            )._create_payments()
        # a company next to it, on the same days
        account = self.other["default_account_revenue"]
        bank = self.other["default_account_assets"]
        Move.with_company(self.other["company"]).create(
            {
                "date": "2024-05-05",
                "journal_id": self.other["default_journal_misc"].id,
                "line_ids": [
                    Command.create({"account_id": account.id, "balance": -7777.77}),
                    Command.create({"account_id": bank.id, "balance": 7777.77}),
                ],
            }
        ).action_post()
        self.env.flush_all()

    def sql(self, since, until, types=("%",), column="balance"):
        """{account: sum} of the posted items of the company"""
        self.env.cr.execute(
            f"""SELECT l.account_id, sum(l.{column}) FROM account_move_line l
                  JOIN account_account a ON a.id = l.account_id
                 WHERE l.company_id = %s AND l.parent_state = 'posted'
                   AND l.date BETWEEN %s AND %s AND a.account_type LIKE ANY(%s)
              GROUP BY 1""",
            (self.company.id, since, until, list(types)),
        )
        return defaultdict(float, {k: float(v) for k, v in self.env.cr.fetchall()})

    def report(self, name, **vals):
        wizard = self.env[f"{name}.report.wizard"].create(
            {"company_id": self.company.id, **vals}
        )
        data = wizard._prepare_report_data()
        model = f"report.account_financial_report.{name.replace('.', '_')}"
        return wizard, data, self.env[model]._get_report_values(wizard.ids, data)

    def check_sheet(self, name, wizard, data):
        """The Excel file can be made and read, and no cell is an error"""
        report = self.env[f"report.a_f_r.report_{name}_xlsx"]
        content, _kind = report.with_context(
            active_model=wizard._name
        ).create_xlsx_report(wizard.ids, data)
        book = openpyxl.load_workbook(io.BytesIO(content))
        values = [c for row in book.active.iter_rows(values_only=True) for c in row]
        self.assertFalse([v for v in values if isinstance(v, str) and v[:1] == "#"])
        return values

    def assertSame(self, found, expected, message):
        """Two {key: amount}, where a missing amount is zero"""
        for key in set(found) | set(expected):
            self.assertAlmostEqual(
                found.get(key, 0.0), expected.get(key, 0.0), 2, f"{message}: {key}"
            )

    def test_reports_tie_to_the_ledger(self):
        for seed in SEEDS:
            with self.subTest(seed=seed), self.cr.savepoint() as savepoint:
                rng = random.Random(seed)
                self.fill(rng)
                self.assertAlmostEqual(
                    sum(self.sql(date(1900, 1, 1), date(2100, 1, 1)).values()), 0, 2
                )
                periods = [
                    (date(2024, 1, 1), date(2024, 12, 31)),
                    (date(2025, 1, 1), date(2025, 1, 31)),
                    (date(2024, 4, 1), date(2024, 6, 30)),
                    (date(2024, 11, 15), date(2025, 2, 14)),
                ]
                self.env.flush_all()
                self.env.cr.execute("ANALYZE account_partial_reconcile")
                for since, until in periods:
                    self.check_ledgers(since, until)
                for day in (date(2024, 2, 29), date(2024, 12, 31), date(2025, 6, 15)):
                    self.check_open_items(day)
                    self.check_statements(day)
                savepoint.rollback()
                self.env.invalidate_all()

    def check_ledgers(self, since, until):
        what = f"{since} - {until}"
        before = since - timedelta(days=1)
        first = date(1900, 1, 1)
        year = date(since.year, 1, 1)
        opening = self.sql(first, before, ("asset%", "liability%", "equity%"))
        if year <= before:
            for account, amount in self.sql(year, before, PROFIT).items():
                opening[account] += amount
        unaffected = self.company.get_unaffected_earnings_account().id
        earlier = year - timedelta(days=1)
        opening[unaffected] += sum(self.sql(first, earlier, PROFIT).values())
        debit = self.sql(since, until, column="debit")
        credit = self.sql(since, until, column="credit")
        closing = dict(opening)
        for account, amount in self.sql(since, until).items():
            closing[account] = closing.get(account, 0.0) + amount

        wizard, data, values = self.report(
            "trial.balance", date_from=since, date_to=until, hide_account_at_0=False
        )
        rows = {r["id"]: r for r in values["trial_balance"] if isinstance(r["id"], int)}
        for key, expected in (
            ("initial_balance", opening),
            ("debit", debit),
            ("credit", credit),
            ("ending_balance", closing),
        ):
            self.assertSame(
                {k: r[key] for k, r in rows.items()}, expected, f"trial {key} {what}"
            )
        self.check_sheet("trial_balance", wizard, data)

        for centralize in (True, False):
            for grouped in ("none", "partners", "taxes"):
                wizard, data, values = self.report(
                    "general.ledger",
                    date_from=since,
                    date_to=until,
                    hide_account_at_0=False,
                    centralize=centralize,
                    grouped_by=grouped,
                    show_cost_center=True,
                    foreign_currency=True,
                )
                if not centralize:
                    self.check_sheet("general_ledger", wizard, data)
                rows = {r["id"]: r for r in values["general_ledger"]}
                for key, expected in (("init_bal", opening), ("fin_bal", closing)):
                    self.assertSame(
                        {k: r[key]["balance"] for k, r in rows.items()},
                        expected,
                        f"general {key} {centralize} {grouped} {what}",
                    )

        journals = self.env["account.journal"].search(
            [("company_id", "=", self.company.id)]
        )
        wizard, data, values = self.report(
            "journal.ledger",
            date_from=since,
            date_to=until,
            journal_ids=[Command.set(journals.ids)],
            move_target="posted",
        )
        for key, expected in (("debit", debit), ("credit", credit)):
            self.assertAlmostEqual(
                sum(journal[key] for journal in values["Journal_Ledgers"]),
                sum(expected.values()),
                2,
                f"journals {key} {what}",
            )
        self.check_sheet("journal_ledger", wizard, data)

        values = self.vat_report(since, until)
        self.env.cr.execute(
            """SELECT coalesce(sum(balance) FILTER (WHERE tax_line_id IS NOT NULL), 0),
                      coalesce(sum(balance) FILTER (WHERE EXISTS (
                        SELECT 1 FROM account_move_line_account_tax_rel r
                         WHERE r.account_move_line_id = l.id)), 0)
                 FROM account_move_line l WHERE company_id = %s
                  AND parent_state = 'posted' AND date BETWEEN %s AND %s""",
            (self.company.id, since, until),
        )
        tax, net = map(float, self.env.cr.fetchone())
        self.assertAlmostEqual(sum(r["tax"] for r in values["vat_report"]), tax, 2)
        self.assertAlmostEqual(sum(r["net"] for r in values["vat_report"]), net, 2)

    def vat_report(self, since, until):
        wizard = self.env["vat.report.wizard"].create(
            {"company_id": self.company.id, "date_from": since, "date_to": until}
        )
        data = wizard._prepare_report_data()
        model = self.env["report.account_financial_report.vat_report"]
        values = model._get_report_values(wizard.ids, data)
        self.check_sheet("vat_report", wizard, data)
        return values

    def open_on(self, day):
        """{account: what was open on a day}, from the matches made up to that day"""
        self.env.cr.execute(
            """SELECT l.account_id, sum(l.balance
                 - coalesce((SELECT sum(p.amount) FROM account_partial_reconcile p
                              WHERE p.debit_move_id = l.id AND p.max_date <= %(day)s), 0)
                 + coalesce((SELECT sum(p.amount) FROM account_partial_reconcile p
                              WHERE p.credit_move_id = l.id AND p.max_date <= %(day)s), 0))
                 FROM account_move_line l JOIN account_account a ON a.id = l.account_id
                WHERE l.company_id = %(company)s AND l.parent_state = 'posted'
                  AND l.date <= %(day)s
                  AND a.account_type IN ('asset_receivable', 'liability_payable')
             GROUP BY 1""",
            {"day": day, "company": self.company.id},
        )
        return {k: float(v) for k, v in self.env.cr.fetchall()}

    def check_open_items(self, day):
        expected = self.open_on(day)
        accounts = [Command.set(list(expected))]
        for name in ("open.items", "aged.partner.balance"):
            wizard = self.env[f"{name}.report.wizard"].create(
                {"company_id": self.company.id, "date_at": day, "account_ids": accounts}
            )
            data = {**wizard._prepare_report_data(), "date_at": str(day)}
            table = name.replace(".", "_")
            model = self.env[f"report.account_financial_report.{table}"]
            values = model._get_report_values(wizard.ids, data)
            if name == "open.items":
                found = {
                    account: total["residual"]
                    for account, total in values["total_amount"].items()
                }
            else:
                found = {}
                for row in values[table]:
                    account = self.env["account.account"].search(
                        [("code", "=", row["code"])]
                    )
                    found[account.id] = row["residual"]
                    parts = ("current", "30_days", "60_days", "90_days", "120_days")
                    self.assertAlmostEqual(
                        sum(row[part] for part in (*parts, "older")), row["residual"], 2
                    )
            self.assertSame(found, expected, f"{name} on {day}")
            self.check_sheet(table, wizard, data)

    def check_statements(self, day):
        """Profit and Loss and Balance Sheet, every column"""

        def month(moved):
            first = (day.replace(day=1) - timedelta(days=1)).replace(day=1)
            start = first if moved else day.replace(day=1)
            last = calendar.monthrange(start.year, start.month)[1]
            return start, start.replace(day=last)

        def year(moved):
            return date(day.year - moved, 1, 1), date(day.year - moved, 12, 31)

        profit = self.matrix("pan_accounting.mis_instance_pl", day)
        for column, period in enumerate((month(0), month(1), year(0), year(1))):
            net = -sum(self.sql(*period, PROFIT).values())
            self.assertAlmostEqual(profit["net"][column], net, 2, f"{period} on {day}")
        sheet = self.matrix("pan_accounting.mis_instance_bs", day)
        first = date(1900, 1, 1)
        for column, until in enumerate((month(0)[1], month(1)[1], year(1)[1])):
            assets = sum(self.sql(first, until, ("asset%",)).values())
            result = -sum(self.sql(date(until.year, 1, 1), until, PROFIT).values())
            for name, expected in (
                ("assets", assets),
                ("passiva", assets),
                ("result", result),
            ):
                self.assertAlmostEqual(
                    sheet[name][column], expected, 2, f"{name} {until} on {day}"
                )

    def matrix(self, xmlid, day):
        self.env.invalidate_all()
        report = self.env.ref(xmlid).with_context(
            allowed_company_ids=self.company.ids, mis_pivot_date=day
        )
        return {
            row.kpi.name: [float(cell.val or 0.0) for cell in row.iter_cells() if cell]
            for row in report._compute_matrix().iter_rows()
            if not row.account_id
        }
