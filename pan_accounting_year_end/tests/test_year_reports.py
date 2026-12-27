# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

import io

from lxml import etree

from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import tagged

from .common import YearEndCommon


@tagged("post_install", "-at_install")
class TestYearReports(YearEndCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        for day, amount in (
            ("2023-04-01", 70),
            ("2024-04-01", 200.10),
            ("2025-04-01", 310.55),
            ("2026-01-05", 999),
        ):
            cls.entry(day, (cls.bank, amount), (cls.revenue, -amount))
        cls.entry("2024-07-01", (cls.expense, 50), (cls.accrual, -50))
        cls.entry("2025-07-01", (cls.accrual, 20), (cls.bank, -20))
        cls.entry("2025-02-01", (cls.bank, 1000), (cls.equity, -1000))
        cls.entry("2025-08-01", (cls.bank, 5), (cls.equity, -5), post=False)

    def balance(self, account, end, start="1900-01-01"):
        [(amount,)] = self.sql(
            "SELECT COALESCE(SUM(l.debit - l.credit), 0) FROM account_move_line l "
            "JOIN account_move m ON m.id = l.move_id WHERE m.state = 'posted' "
            "AND l.account_id = %s AND l.date BETWEEN %s AND %s AND l.company_id = %s",
            account.id,
            start,
            end,
            self.company.id,
        )
        return float(amount)

    def assertCells(self, cells, expected):
        self.assertEqual([round(c + 0.0, 2) for c in cells], expected)

    def name(self, account):
        return f"{account.code} {account.name}"

    def test_trial_balance(self):
        [sheet] = self.report("trial_balance")._pan_sheets()
        rows = self.rows(sheet)
        self.assertCells(
            rows[self.name(self.bank)], [270.10, 270.10, 1310.55, 20, 1560.65, 1290.55]
        )
        self.assertAlmostEqual(self.balance(self.bank, "2025-12-31"), 1560.65)
        self.assertCells(
            rows[self.name(self.revenue)], [-200.10, 0, 0, 310.55, -310.55, -110.45]
        )
        self.assertCells(rows[self.name(self.expense)], [50, 0, 0, 0, 0, -50])
        # Not allocated: until 2023 for last year, until 2024 for this year
        self.assertCells(
            rows["Result of earlier years, not allocated"],
            [-70, -220.10, 0, 0, -220.10, -150.10],
        )
        total = rows["Total"]
        self.assertCells(total[:2] + total[4:], [0, 0, 0, 0])
        self.assertAlmostEqual(total[2], total[3])
        self.assertEqual(sheet["blocks"][0]["rows"][-1][0], "total")

    def test_equity(self):
        [sheet] = self.report("equity")._pan_sheets()
        rows = self.rows(sheet)
        self.assertCells(rows[self.name(self.equity)], [0, 1000, 0, 1000])
        self.assertCells(rows["Result of this year"], [0, 310.55, 0, 310.55])
        self.assertCells(rows["Equity"], [220.10, 1310.55, 0, 1530.65])
        [(assets,)] = self.sql(
            "SELECT SUM(l.balance) FROM account_move_line l "
            "JOIN account_account a ON a.id = l.account_id "
            "WHERE l.parent_state = 'posted' AND l.date <= '2025-12-31' "
            "AND l.company_id = %s AND (a.account_type LIKE 'asset%%' "
            "OR a.account_type LIKE 'liability%%')",
            self.company.id,
        )
        self.assertAlmostEqual(rows["Equity"][3], float(assets))

    def test_equity_after_allocation(self):
        unaffected = self.company.get_unaffected_earnings_account()
        self.entry("2025-06-01", (unaffected, 220.10), (self.equity, -220.10))
        [sheet] = self.report("equity")._pan_sheets()
        rows = self.rows(sheet)
        self.assertCells(rows[self.name(self.equity)], [0, 1220.10, 0, 1220.10])
        self.assertCells(
            rows["Result of earlier years, not allocated"], [220.10, 0, -220.10, 0]
        )
        self.assertNotIn(self.name(unaffected), rows)
        self.assertCells(rows["Equity"], [220.10, 1530.65, -220.10, 1530.65])

    def test_allocation_two_years_in_a_row(self):
        """The result of 2025 goes to the reserves in 2026, a part of that of 2026 in
        2027. The line has what is left of it, and is gone when nothing is."""
        unaffected = self.company.get_unaffected_earnings_account()
        text = "Result of earlier years, not allocated"
        # Until 2025: 70 + 150.10 + 310.55. Of 2026: 999 and 400
        self.entry("2026-03-01", (unaffected, 530.65), (self.equity, -530.65))
        self.entry("2026-05-01", (self.bank, 400), (self.revenue, -400))
        self.entry("2027-03-01", (unaffected, 150), (self.equity, -150))
        self.entry("2028-03-01", (unaffected, 1249), (self.equity, -1249))
        for year, earlier, trial in (
            (2026, [530.65, 0, -530.65, 0], [-220.10, -530.65, 530.65, 0, 0, 220.10]),
            (2027, [1399, 0, -150, 1249], [0, -1399, 150, 0, -1249, -1249]),
            (2028, [1249, 0, -1249, 0], [-1249, -1249, 1249, 0, 0, 1249]),
            (2029, None, None),
        ):
            day = f"{year}-12-31"
            with self.subTest(year=year):
                [sheet] = self.report("equity", day, show_items=True)._pan_sheets()
                rows = self.rows(sheet)
                self.assertNotIn(self.name(unaffected), rows)
                [(total,)] = self.sql(
                    "SELECT -SUM(l.balance) FROM account_move_line l "
                    "JOIN account_account a ON a.id = l.account_id "
                    "WHERE l.parent_state = 'posted' AND l.date <= %s "
                    "AND l.company_id = %s AND split_part(a.account_type, '_', 1) "
                    "IN ('equity', 'income', 'expense')",
                    day,
                    self.company.id,
                )
                self.assertAlmostEqual(rows["Equity"][3], float(total))
                # The entries of the year still name the account
                items = [row[1] for row in sheet["blocks"][1]["rows"]]
                self.assertEqual(
                    [item[4] for item in items if item[2] == self.name(unaffected)],
                    [earlier[2]] if earlier else [],
                )
                [sheet] = self.report("trial_balance", day)._pan_sheets()
                book = self.rows(sheet)
                self.assertNotIn(self.name(unaffected), book)
                self.assertAlmostEqual(book["Total"][4], 0)
                if earlier:
                    self.assertCells(rows[text], earlier)
                    self.assertCells(book[text], trial)
                else:
                    self.assertNotIn(text, rows)

    def test_receivables(self):
        def item(partner, amount, day, due):
            more = {"partner_id": partner.id, "date_maturity": due}
            return self.entry(
                day, (self.receivable, amount, more), (self.revenue, -amount)
            ).line_ids[0]

        old = item(self.customer, 121, "2025-08-01", "2025-08-31")
        paid = item(self.customer, -21, "2025-10-01", "2025-10-01")
        later = item(self.customer, -100, "2026-01-01", "2026-01-01")
        (old + paid + later).reconcile()
        item(self.other, 33.33, "2025-12-20", "2026-01-20")
        [sheet] = self.report("receivable", show_items=False)._pan_sheets()
        rows = self.rows(sheet)
        self.assertCells(rows[self.customer.display_name][2:], [100, 0, 0, 0, 0, 100])
        self.assertCells(rows[self.other.display_name][2:], [33.33, 33.33, 0, 0, 0, 0])
        self.assertCells(rows["Total"][2:3], [133.33])
        self.assertAlmostEqual(self.balance(self.receivable, "2025-12-31"), 133.33)
        self.assertCells(self.rows(sheet, 1)["Total"], [133.33, 133.33, 0])
        [sheet] = self.report("receivable")._pan_sheets()
        self.assertIn(old.move_id.name, self.rows(sheet, kind="item"))

    def test_credit_note_of_the_next_year(self):
        """The invoice was open on the balance sheet date, whatever came later"""
        invoice = self.init_invoice(
            "out_invoice", self.customer, "2025-11-01", post=True, amounts=[80]
        )
        total = invoice.amount_total
        self.env["account.move.reversal"].with_context(
            active_model="account.move", active_ids=invoice.ids
        ).create(
            {"date": "2026-02-01", "journal_id": invoice.journal_id.id}
        ).modify_moves()
        self.assertEqual(invoice.amount_residual, 0)
        for day, amount in (("2025-12-31", total), ("2026-12-31", 0)):
            self.assertAlmostEqual(self.balance(self.receivable, day), amount)
            [sheet] = self.report("receivable", day)._pan_sheets()
            self.assertCells(
                self.rows(sheet, 1).get("Total", [0, 0, 0]), [amount, amount, 0]
            )

    def test_payables_are_positive(self):
        more = {"partner_id": self.other.id, "date_maturity": "2025-12-01"}
        self.entry("2025-11-01", (self.payable, -60, more), (self.expense, 60))
        [sheet] = self.report("payable")._pan_sheets()
        self.assertCells(self.rows(sheet)["Total"][2:], [60, 0, 60, 0, 0, 0])

    def test_foreign_items(self):
        currency = self.setup_other_currency("GBP", rates=[("2025-01-01", 2.0)])
        more = {"partner_id": self.customer.id, "currency_id": currency.id}
        self.entry(
            "2025-06-01",
            (self.receivable, 50.01, {**more, "amount_currency": 100.02}),
            (self.revenue, -50.01),
        )
        [sheet] = self.report("receivable")._pan_sheets()
        self.assertCells(self.rows(sheet, 1)["Total"], [50.01, 50.01, 0])

    def test_specification(self):
        [sheet] = self.report("specification")._pan_sheets()
        titles = [block["title"] for block in sheet["blocks"]]
        self.assertIn(self.name(self.accrual), titles)
        block = titles.index(self.name(self.accrual))
        self.assertCells(self.rows(sheet, block)["Total"], [-50, 20, -30])
        self.accrual.reconcile = True
        self.env["account.move.line"].search(
            [("account_id", "=", self.accrual.id)]
        ).reconcile()
        [sheet] = self.report(
            "specification", account_ids=[Command.set(self.accrual.ids)]
        )._pan_sheets()
        [item, total] = sheet["blocks"][0]["rows"]
        self.assertEqual(item[1][-2:], [-50, -30])
        self.assertEqual(total[1][-1], self.balance(self.accrual, "2025-12-31"))

    # --- Fixed assets -----------------------------------------------------------------------

    def _assets(self):
        cost = self.company_data["default_account_assets"]
        spent = cost.copy({"name": "Depreciation", "code": "151099"})
        profile = self.env["account.asset.profile"].create(
            {
                "name": "Machines",
                "account_asset_id": cost.id,
                "account_depreciation_id": spent.id,
                "account_expense_depreciation_id": self.expense.id,
                "account_plus_value_id": self.revenue.id,
                "account_min_value_id": self.expense.id,
                "account_residual_value_id": self.expense.id,
                "journal_id": self.company_data["default_journal_misc"].id,
                "method_time": "year",
                "method_number": 4,
                "method_period": "year",
            }
        )
        assets = self.env["account.asset"]
        for name, value, day in (
            ("Press", 1000, "2024-01-01"),
            ("Lathe", 400, "2024-01-01"),
            ("Drill", 800, "2025-01-01"),
        ):
            asset = assets.create(
                {
                    "name": name,
                    "profile_id": profile.id,
                    "purchase_value": value,
                    "date_start": day,
                }
            )
            asset.validate()
            asset.compute_depreciation_board()
            move = self.entry(day, (cost, value), (self.bank, -value))
            line = move.line_ids.filtered(lambda line: line.account_id == cost)
            line.with_context(
                allow_asset=True, allow_asset_removal=True
            ).asset_id = asset
            assets += asset
        assets._compute_entries(self.day("2025-12-31"))
        return cost, spent, assets

    def test_fixed_assets(self):
        cost, spent, assets = self._assets()
        # Lathe sold on 31 December: 400, of which 200 written off
        remove = (
            self.env["account.asset.remove"]
            .with_context(active_id=assets[1].id, active_ids=assets[1].ids)
            .create({"date_remove": "2025-12-31", "posting_regime": "residual_value"})
        )
        action = remove.remove()
        move = self.env["account.move"].search(action["domain"])
        report = self.report("assets")
        [sheet] = report._pan_sheets()
        # Opening, additions, disposals, closing
        self.assertCells(self.rows(sheet, 0)["Machines"], [1400, 800, -400, 1800])
        # Opening, disposals, depreciation, closing: 250 + 100, and 250 + 100 + 200
        self.assertCells(self.rows(sheet, 1)["Machines"], [350, -200, 550, 700])
        self.assertCells(self.rows(sheet, 2)["Machines"], [1050, 1100])
        # The entry of the sale is a draft still, and the report says so
        reasons = {row[1][1] for row in sheet["blocks"][4]["rows"][:-1]}
        self.assertEqual(reasons, {"Draft entry"})
        move.action_post()
        [sheet] = report._pan_sheets()
        self.assertEqual(len(sheet["blocks"]), 4)
        accounts = self.rows(sheet, 3)
        self.assertCells(accounts[self.name(cost)], [1800, 1800, 0])
        self.assertCells(accounts[self.name(spent)], [-700, -700, 0])
        self.assertAlmostEqual(self.balance(cost, "2025-12-31"), 1800)
        self.assertAlmostEqual(self.balance(spent, "2025-12-31"), -700)
        # The next year starts with what was left
        [sheet] = self.report("assets", "2026-12-31")._pan_sheets()
        self.assertCells(self.rows(sheet, 0)["Machines"], [1800, 0, 0, 1800])

    def test_fixed_assets_worth_more(self):
        """What a change adds to the value of an asset was not bought"""
        if "pan.asset.change" not in self.env:
            self.skipTest("Without the app that changes assets")
        cost, _spent, assets = self._assets()
        day = self.day("2026-07-01")
        change = assets[0]._pan_modify(
            "reevaluate",
            day,
            value=assets[0]._pan_book_value(day) + 700,
            account=self.equity,
        )
        self.assertEqual(change.increase_asset_id.purchase_value, 700)
        names = ["Opening", "Additions", "Disposals", "Closing"]
        for year, columns, cells in (
            (2025, names, [1400, 800, 0, 2200]),
            (2026, [*names[:2], "Revaluation", *names[2:]], [2200, 0, 700, 0, 2900]),
            (2027, names, [2900, 0, 0, 2900]),
        ):
            with self.subTest(year=year):
                [sheet] = self.report("assets", f"{year}-12-31")._pan_sheets()
                found = [name for name, _kind in sheet["blocks"][0]["columns"]]
                self.assertEqual(found[1:], columns)
                self.assertCells(self.rows(sheet)["Total"], cells)
                self.assertEqual(len(sheet["blocks"][1]["columns"]), 5)
                accounts = self.rows(sheet, 3)
                self.assertCells(accounts[self.name(cost)], [cells[-1]] * 2 + [0])

    def test_fixed_assets_difference(self):
        cost, _spent, _assets = self._assets()
        self.entry(
            "2025-03-01",
            (cost, 77, {"asset_profile_id": False}),
            (self.bank, -77),
        )
        [sheet] = self.report("assets")._pan_sheets()
        [row, total] = sheet["blocks"][4]["rows"]
        self.assertEqual(row[1][1:], ["Entries without an asset", "", 77])
        self.assertEqual(total[1][-1], 77)
        self.assertCells(self.rows(sheet, 3)[self.name(cost)], [2200, 2277, 77])

    def test_draft_asset(self):
        cost, _spent, _assets = self._assets()
        # The profile of the account makes a draft asset of it
        self.entry("2025-03-01", (cost, 77), (self.bank, -77))
        [sheet] = self.report("assets")._pan_sheets()
        [row, _total] = sheet["blocks"][4]["rows"]
        self.assertEqual((row[1][1], row[1][3]), ("Draft asset", 77))

    # --- The next year, a long year, a branch ------------------------------------------------

    def _ledgers(self, company, start, end):
        """(line for earlier results in the trial balance, the same in the ledger)"""
        account = company.get_unaffected_earnings_account()
        found = []
        for model, report in (
            ("trial.balance.report.wizard", "trial_balance"),
            ("general.ledger.report.wizard", "general_ledger"),
        ):
            wizard = self.env[model].create(
                {
                    "company_id": company.id,
                    "date_from": start,
                    "date_to": end,
                    "target_move": "posted",
                    "hide_account_at_0": False,
                    **({} if report == "trial_balance" else {"grouped_by": "none"}),
                }
            )
            data = {
                **wizard._prepare_report_data(),
                **getattr(wizard, f"_prepare_report_{report}")(),
            }
            values = self.env[
                f"report.account_financial_report.{report}"
            ]._get_report_values(wizard.ids, data)
            if report == "trial_balance":
                rows = {
                    row["id"]: row["initial_balance"]
                    for row in values["trial_balance"]
                    if row.get("type") == "account_type" or row.get("id")
                }
            else:
                rows = {
                    row["id"]: row["init_bal"]["balance"]
                    for row in values["general_ledger"]
                }
            found.append(round(rows.get(account.id, 0.0), 2))
            found.append(round(rows.get(self.revenue.id, 0.0), 2))
        return found

    def test_ledgers_before_and_after_allocation(self):
        # Until 2025: 70 + 200.10 - 50 + 310.55
        self.assertEqual(
            self._ledgers(self.company, "2026-01-01", "2026-12-31"),
            [-530.65, 0, -530.65, 0],
        )
        unaffected = self.company.get_unaffected_earnings_account()
        self.entry("2025-12-31", (unaffected, 530.65), (self.equity, -530.65))
        self.assertEqual(
            self._ledgers(self.company, "2026-01-01", "2026-12-31"), [0, 0, 0, 0]
        )

    def test_ledgers_of_a_long_year(self):
        """October 2024 to December 2025: the revenue of 2025 is of that year"""
        self.env["account.fiscal.year"].create(
            {
                "name": "Long",
                "date_from": "2024-04-01",
                "date_to": "2025-12-31",
                "company_id": self.company.id,
            }
        )
        # In the middle of it, the revenue since April 2024 is not of an earlier year
        self.assertEqual(
            self._ledgers(self.company, "2025-05-01", "2025-12-31"),
            [-70, -510.65, -70, -510.65],
        )

    def test_year_from_july(self):
        self.company.write({"fiscalyear_last_month": "6", "fiscalyear_last_day": 30})
        report = self.report("trial_balance", "2025-06-30")
        self.assertEqual(report.date_from, self.day("2024-07-01"))
        self.assertEqual(report.compare_from, self.day("2023-07-01"))
        [sheet] = report._pan_sheets()
        rows = self.rows(sheet)
        self.assertCells(rows[self.name(self.revenue)][:1], [-200.10])
        self.assertCells(rows[self.name(self.revenue)][4:5], [-310.55])
        self.assertEqual(
            self._ledgers(self.company, "2025-07-01", "2026-06-30"),
            [-530.65, 0, -530.65, 0],
        )

    def test_branch(self):
        branch = self.env["res.company"].create(
            {"name": "Branch", "parent_id": self.company.id}
        )
        self.env.user.company_ids += branch
        journal = self.env["account.journal"].create(
            {"name": "B", "code": "BRM", "type": "general", "company_id": branch.id}
        )
        self.entry(
            "2025-05-05",
            (self.bank, 11),
            (self.revenue, -11),
            company=branch,
            journal=journal,
        )
        both = self.company + branch
        [sheet] = self.report(
            "trial_balance", company_ids=[Command.set(both.ids)]
        )._pan_sheets()
        self.assertCells(self.rows(sheet)[self.name(self.revenue)][4:5], [-321.55])
        [sheet] = self.report(
            "trial_balance", company_ids=[Command.set(branch.ids)]
        )._pan_sheets()
        self.assertCells(self.rows(sheet)[self.name(self.revenue)][4:5], [-11])
        self.assertCells(self.rows(sheet)["Total"][4:5], [0])

    def test_two_companies_with_other_years(self):
        other = self.setup_other_company()["company"]
        other.write(
            {
                "fiscalyear_last_month": "6",
                "fiscalyear_last_day": 30,
            }
        )
        if other.currency_id != self.company.currency_id:
            other.currency_id = self.company.currency_id
        report = self.report(
            "trial_balance", company_ids=[Command.set((self.company + other).ids)]
        )
        with self.assertRaises(UserError):
            report._pan_sheets()

    # --- The file ----------------------------------------------------------------------------

    def test_whole_file(self):
        from openpyxl import load_workbook

        self._assets()
        # A label that starts like a formula stays text
        self.entry(
            "2025-09-01",
            (self.bank, 3),
            (self.equity, -3, {"name": '=HYPERLINK("http://x")'}),
        )
        report = self.report("all")
        content, kind = self.env["ir.actions.report"]._render(
            "pan_accounting_year_end.xlsx", report.ids
        )
        self.assertEqual(kind, "xlsx")
        book = load_workbook(io.BytesIO(content))
        for name in (
            "Balance Sheet",
            "Profit and Loss",
            "Trial Balance",
            "Equity",
            "Fixed Assets",
            "Open Receivables",
            "Open Payables",
            "Specification",
            "Turnover and VAT",
        ):
            self.assertIn(name, book.sheetnames)
        cells = {
            row[0].value: row[1].value for row in book["Profit and Loss"].iter_rows()
        }
        self.assertIn(310.55, cells.values())
        labels = [cell for row in book["Equity"].iter_rows() for cell in row]
        [formula] = [c for c in labels if str(c.value).startswith("=HYPER")]
        self.assertEqual(formula.data_type, "s")
        html, _kind = self.env["ir.actions.report"]._render_qweb_html(
            "pan_accounting_year_end.report_year", report.ids
        )
        self.assertIn(b"Trial Balance with Last Year", html)

    def test_button(self):
        action = self.closing().action_year_file()
        report = (
            self.env["pan.year.report"].with_context(**action["context"]).create({})
        )
        self.assertEqual(report.report, "all")
        self.assertEqual(report.date_from, self.day("2025-01-01"))
        for button in ("action_pdf", "action_xlsx", "action_view"):
            self.assertEqual(getattr(report, button)()["type"], "ir.actions.report")

    def test_long_lists(self):
        """200 rows on the screen and in the PDF, totals over all, Excel complete"""
        from openpyxl import load_workbook

        count, amounts = 230, range(1, 231)
        for number in amounts:
            self.entry(
                "2025-03-01",
                (self.receivable, number, {"partner_id": self.customer.id}),
                (self.revenue, -number, {"name": f"Sale {number:04}"}),
            )
        report = self.report("all")
        html = (
            self.env["ir.actions.report"]
            ._render_qweb_html("pan_accounting_year_end.report_year", report.ids)[0]
            .decode()
        )
        page = etree.HTML(html)
        for table in page.iterfind(".//table"):
            self.assertLessEqual(len(table.findall("tbody/tr")), 210)
        [block] = [
            block
            for sheet in report._pan_sheets()
            if sheet["code"] == "receivable"
            for block in sheet["blocks"][:1]
        ]
        shown = report._pan_shown_rows({"code": "receivable"}, block)
        [more] = [row[1][0] for row in shown if row[0] == "more"]
        self.assertIn(more, html)
        every, some = (
            sum(row[0] in ("line", "item") for row in rows)
            for rows in (block["rows"], shown)
        )
        self.assertGreaterEqual(every, count)
        self.assertEqual(more, f"and {every - some} more, see the Excel file")
        totals = [row for row in shown if row[0] == "total"]
        self.assertEqual(totals, [r for r in block["rows"] if r[0] == "total"])
        self.assertIn(sum(amounts), totals[-1][1])
        content = self.env["ir.actions.report"]._render(
            "pan_accounting_year_end.xlsx", report.ids
        )[0]
        book = load_workbook(io.BytesIO(content))
        cells = [
            cell.value for sheet in book for row in sheet.iter_rows() for cell in row
        ]
        self.assertFalse([c for c in cells if "see the Excel" in str(c)])
        found = {
            cell.value for row in book["Open Receivables"].iter_rows() for cell in row
        }
        self.assertLessEqual(set(amounts), found)
