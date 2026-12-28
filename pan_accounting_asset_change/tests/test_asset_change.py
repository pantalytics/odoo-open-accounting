# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

import random
from calendar import monthrange
from contextlib import contextmanager
from datetime import date, timedelta
from decimal import Decimal
from runpy import run_path

from freezegun import freeze_time
from lxml import etree

from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, tagged
from odoo.tools.misc import file_path

from odoo.addons.pan_accounting.tests.test_depreciation import AssetCommon


def dec(amount):
    return Decimal(str(round(amount, 2)))


@tagged("post_install", "-at_install")
class TestAssetChange(AssetCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.manager = cls.user_of(cls.company, "manager")
        cls.loss = cls.company_data["default_account_expense"].copy()
        cls.gain = cls.company_data["default_account_revenue"].copy()
        cls.reserve = cls.company_data["default_account_revenue"].copy(
            {"account_type": "equity", "name": "Revaluation Reserve"}
        )
        cls.contra = cls.env["account.account"].create(
            {
                "name": "Bought",
                "code": "BUY99",
                "account_type": "liability_current",
            }
        )

    def running(
        self, start=date(2025, 1, 1), years=5, value=6000.0, booked=True, **vals
    ):
        """An asset that runs, with what it cost in the books"""
        asset = self.board(start, years, value, **vals).asset_id
        asset.validate()
        if booked:
            Move = self.env["account.move"].with_context(
                skip_asset_creation_on_post=True
            )
            Move.create(
                {
                    "date": start,
                    "journal_id": self.profile.journal_id.id,
                    "line_ids": [
                        Command.create(
                            {
                                "account_id": account.id,
                                "debit": max(amount, 0),
                                "credit": max(-amount, 0),
                            }
                        )
                        for account, amount in (
                            (self.fixed, value),
                            (self.contra, -value),
                        )
                    ],
                }
            ).action_post()
        return asset.with_user(self.bookkeeper)

    @contextmanager
    def refused(self, text):
        """As in a request: nothing of it is left"""
        with self.assertRaises(UserError) as caught, self.cr.savepoint():
            yield
        self.env.invalidate_all()
        self.assertRegex(str(caught.exception), text)

    def rows(self, asset, posted=None):
        lines = asset.depreciation_line_ids.filtered(
            lambda line: (
                line.type == "depreciate"
                and (posted is None or bool(line.move_id) == posted)
            )
        )
        return [(line.line_date, line.amount) for line in lines.sorted("line_date")]

    def post(self, asset, day):
        lines = asset.depreciation_line_ids.filtered(
            lambda line: (
                line.type == "depreciate" and line.line_date <= day and not line.move_id
            )
        )
        lines.sorted("line_date").create_move()

    def books(self, account, day=date(2100, 1, 1)):
        self.env.flush_all()
        self.env.cr.execute(
            """SELECT COALESCE(SUM(debit - credit), 0) FROM account_move_line
                WHERE account_id = %s AND parent_state = 'posted' AND date <= %s
                  AND company_id = %s""",
            (account.id, day, self.company.id),
        )
        return self.env.cr.fetchone()[0]

    def check(self, *assets, days=()):
        """What is depreciated and what is left is the cost, in the asset, in OCA's two
        reports and in the accounts."""
        family = assets[0].browse()
        for asset in assets:
            family |= asset._pan_family()
        family = family.sudo()
        cost = gone = Decimal(0)
        for asset in family:
            rows = self.rows(asset)
            total = sum((dec(amount) for _day, amount in rows), Decimal(0))
            if not asset.pan_on_hold:
                self.assertEqual(
                    total + dec(asset.salvage_value), dec(asset.purchase_value)
                )
            sign = 1 if asset.purchase_value > 0 else -1
            for _day, amount in rows:
                self.assertGreater(sign * amount, 0)
            posted = self.rows(asset, posted=True)
            done = sum((dec(amount) for _day, amount in posted), Decimal(0))
            self.assertEqual(dec(asset.value_depreciated), done)
            self.assertEqual(
                dec(asset.value_residual) + done, dec(asset.depreciation_base)
            )
            cost += dec(asset.purchase_value)
            gone += done
        self.assertEqual(dec(self.books(self.fixed)), cost)
        self.assertEqual(dec(self.books(self.profile.account_depreciation_id)), -gone)
        # Without statistics on what this test made, the view of the OCA takes minutes
        self.env.cr.execute("ANALYZE account_asset, account_asset_line")
        self.env.cr.execute(
            """SELECT SUM(gross_value), SUM(posted_value) FROM account_asset_report
                WHERE asset_id IN %s""",
            (tuple(family.ids),),
        )
        gross, posted = self.env.cr.fetchone()
        self.assertEqual(dec(posted), gone)
        self.assertEqual(dec(gross), cost)
        # The Excel report: the value at the end of a day of which all is posted
        for day in days:
            self.assertEqual(
                dec(self.report(family, day)),
                dec(
                    self.books(self.fixed, day)
                    + self.books(self.profile.account_depreciation_id, day)
                ),
                day,
            )

    def report(self, assets, day):
        report = self.env["report.account_asset_management.asset_report_xls"]
        wizard = self.env["wiz.account.asset.report"].new(
            {"date_from": date(day.year, 1, 1), "date_to": day}
        )
        total = 0.0
        for asset in assets.filtered(lambda a: a.date_start <= day):
            entries = []
            report._create_report_entries(
                {"report_type": "active"},
                wizard,
                entries,
                self.env["account.asset.group"],
                {"assets": asset},
                {"no_table": self.env["account.asset"]},
            )
            total += entries[0]["_period_end_value"] + asset.salvage_value
        return total

    def modify(self, asset, day, kind="reevaluate", user=None, **vals):
        """The window, as on the screen"""
        user = user or self.bookkeeper
        action = asset.with_user(user).action_pan_modify()
        form = Form(
            self.env[action["res_model"]]
            .with_user(user)
            .with_context(**action["context"])
        )
        form.date = day
        if not asset.pan_on_hold:
            form.change_type = kind
        for name, value in vals.items():
            setattr(form, name, value)
        form.save().action_modify()
        return asset.pan_change_ids.sorted("id")[-1]

    # Pause ---------------------------------------------------------------------------

    def test_pause_whole_months(self):
        """100 a month, three months nothing, and 100 a month again until the end"""
        asset = self.running()
        self.post(asset, date(2025, 3, 31))
        before = self.rows(asset, posted=True)
        change = self.modify(
            asset, date(2025, 4, 1), "pause", date_resume=date(2025, 7, 1), note="Fire"
        )
        rows = self.rows(asset)
        self.assertEqual([amount for _day, amount in rows], [100.0] * 60)
        months = [(day.year, day.month) for day, _amount in rows]
        self.assertEqual(months[:4], [(2025, 1), (2025, 2), (2025, 3), (2025, 7)])
        self.assertEqual(rows[-1][0], date(2030, 3, 31))
        self.assertEqual(self.rows(asset, posted=True), before)
        self.assertEqual(asset.method_end, date(2030, 3, 31))
        self.assertEqual((change.note, change.value_before), ("Fire", 5700.0))
        self.assertIn("Fire", asset.message_ids[0].body)
        self.assertFalse(asset.pan_on_hold)
        self.check(asset)
        self.post(asset, date(2026, 1, 31))
        self.check(
            asset, days=(date(2025, 3, 31), date(2025, 5, 31), date(2025, 8, 31))
        )

    def test_hold_and_resume(self):
        """From 10 March: 9 of 31 days, and the other 22 in June"""
        asset = self.running()
        self.post(asset, date(2025, 2, 28))
        self.modify(asset, date(2025, 3, 10), "pause")
        self.assertTrue(asset.pan_on_hold)
        self.assertEqual(self.rows(asset)[-1], (date(2025, 3, 9), 29.03))
        self.post(asset, date(2027, 1, 1))
        self.check(asset, days=(date(2025, 3, 31),))
        self.assertEqual(asset.state, "open")
        with self.refused("on hold"):
            asset._pan_modify("reevaluate", date(2025, 5, 1), stop=date(2030, 1, 1))
        with self.refused("Resume after"):
            asset._pan_modify("resume", date(2025, 3, 10))
        self.modify(asset, date(2025, 6, 10))
        rows = self.rows(asset)
        self.assertEqual(
            rows[2:5],
            [
                (date(2025, 3, 9), 29.03),
                (date(2025, 6, 30), 70.97),
                (date(2025, 7, 31), 100.0),
            ],
        )
        self.assertEqual(rows[-1], (date(2030, 3, 31), 100.0))
        self.assertFalse(asset.pan_on_hold)
        self.check(asset)

    def test_pause_per_day(self):
        """As many days later, for the same amount a day"""
        asset = self.running(date(2025, 1, 16), 2, 7300.0, days_calc=True)
        self.post(asset, date(2025, 3, 31))
        self.modify(asset, date(2025, 4, 11), "pause", date_resume=date(2025, 8, 20))
        start, stop = date(2025, 1, 16), date(2027, 1, 15)
        self.assertEqual((stop - start).days + 1, 730)
        expected, day, stop = {}, start, stop + (date(2025, 8, 20) - date(2025, 4, 11))
        while day <= stop:
            if not date(2025, 4, 11) <= day < date(2025, 8, 20):
                expected[day.year, day.month] = (
                    expected.get((day.year, day.month), 0) + 10
                )
            day += timedelta(days=1)
        self.assertEqual(
            {(day.year, day.month): amount for day, amount in self.rows(asset)},
            expected,
        )
        self.assertEqual(self.rows(asset)[-1][0], stop)
        self.check(asset)

    def test_pause_by_year_and_quarter(self):
        """A fiscal year from July, bought on 1 October: 900 in the first year"""
        self.company.write({"fiscalyear_last_month": "6", "fiscalyear_last_day": 30})
        asset = self.running(date(2024, 10, 1), method_period="year")
        self.assertEqual(self.rows(asset)[0], (date(2025, 6, 30), 900.0))
        self.post(asset, date(2025, 6, 30))
        self.modify(asset, date(2025, 10, 1), "pause", date_resume=date(2026, 9, 1))
        self.assertEqual(
            self.rows(asset),
            [
                (date(2025, 6, 30), 900.0),
                (date(2025, 9, 30), 300.0),
                (date(2027, 6, 30), 1000.0),
                (date(2028, 6, 30), 1200.0),
                (date(2029, 6, 30), 1200.0),
                (date(2030, 6, 30), 1200.0),
                (date(2031, 6, 30), 200.0),
            ],
        )
        other = self.running(date(2025, 1, 1), method_period="quarter")
        self.modify(other, date(2025, 2, 1), "pause", date_resume=date(2025, 3, 1))
        self.assertEqual(
            self.rows(other)[:4],
            [
                (date(2025, 1, 31), 100.0),
                (date(2025, 3, 31), 100.0),
                (date(2025, 6, 30), 300.0),
                (date(2025, 9, 30), 300.0),
            ],
        )
        self.check(asset, other)

    def test_random(self):
        """Any asset, any changes: the cost is depreciated, once"""
        rng = random.Random(2026)
        assets = self.env["account.asset"].with_user(self.bookkeeper)
        for number in range(60):
            month = rng.choice((12, 12, 6, 7))
            self.company.write(
                {
                    "fiscalyear_last_month": str(month),
                    "fiscalyear_last_day": 15
                    if month == 7
                    else monthrange(2025, month)[1],
                }
            )
            vals = {
                "method_period": rng.choice(("month", "month", "quarter", "year")),
                "method": rng.choice(
                    (
                        "linear",
                        "linear",
                        "degressive",
                        "degr-linear",
                        "degr-limit",
                        "linear-limit",
                    )
                ),
                "method_progress_factor": 0.4,
                "prorata": rng.random() < 0.7,
                "days_calc": rng.random() < 0.3,
                "salvage_value": rng.choice((0.0, 123.45)),
            }
            start = date(2024, 1, 1) + timedelta(days=rng.randrange(500))
            asset = self.running(
                start, rng.randint(2, 6), round(rng.uniform(900, 50000), 2), **vals
            )
            assets |= asset
            with self.subTest(f"{number}: {start} {vals}"):
                day = start
                for _step in range(rng.randint(1, 4)):
                    if rng.random() < 0.7:
                        waiting = self.rows(asset, posted=False)
                        self.post(
                            asset, waiting[min(rng.randrange(6), len(waiting) - 1)][0]
                        )
                    if asset.state != "open":
                        break
                    day = max(asset._pan_last_posted() or day, day) + timedelta(
                        days=rng.randint(1, 70)
                    )
                    posted = self.rows(asset, posted=True)
                    if (
                        not self.rows(asset, posted=False)
                        or day > self.rows(asset)[-1][0]
                    ):
                        break
                    if rng.random() < 0.5:
                        begin = [r.start for r in asset._pan_rows() if r.stop >= day]
                        later = max(day, begin[0]) + timedelta(
                            days=rng.randint(60, 400)
                        )
                        asset._pan_modify("pause", day, resume=later)
                    else:
                        book = asset._pan_book_value(day)
                        salvage = asset.salvage_value
                        value = max(round(book * rng.choice((0.5, 1, 1.5)), 2), salvage)
                        change = asset._pan_modify(
                            "reevaluate",
                            day,
                            value=value,
                            stop=asset._pan_rows()[-1].stop
                            + timedelta(days=rng.randint(100, 400)),
                            account=self.loss,
                        )
                        own = asset._pan_book_value(day)
                        more = change.increase_asset_id
                        added = more._pan_book_value(day) if more else 0.0
                        self.assertEqual(dec(own + added), dec(value))
                    self.assertEqual(
                        self.rows(asset, posted=True)[: len(posted)], posted
                    )
        self.check(assets)

    # Re-evaluate ------------------------------------------------------------------------

    def test_longer_life(self):
        """5700 is left, over 33 months instead of 57"""
        asset = self.running()
        self.post(asset, date(2025, 3, 31))
        self.modify(asset, date(2025, 4, 1), months=33)
        rows = self.rows(asset, posted=False)
        self.assertEqual(len(rows), 33)
        self.assertEqual(rows[-1][0], date(2027, 12, 31))
        so_far = Decimal(0)
        for number, (_day, amount) in enumerate(rows, 1):
            so_far += dec(amount)
            right = (Decimal(5700) * number / 33).quantize(Decimal("0.01"))
            self.assertLessEqual(abs(so_far - right), Decimal("0.01"))
        self.assertEqual((asset.method_number, asset.method_end), (3, False))
        self.check(asset)

    def test_salvage_value(self):
        asset = self.running()
        self.post(asset, date(2025, 12, 31))
        self.modify(asset, date(2026, 1, 1), salvage_value=1200.0)
        self.assertEqual(self.rows(asset, posted=False)[0][1], 75.0)
        self.assertEqual(asset.depreciation_base, 4800.0)
        self.assertEqual(
            asset.depreciation_line_ids.filtered(lambda ln: ln.type == "create").amount,
            4800.0,
        )
        self.post(asset, date(2027, 1, 31))
        self.check(asset, days=(date(2026, 1, 31), date(2026, 12, 31)))
        with self.refused("salvage"):
            self.modify(asset, date(2027, 2, 1), salvage_value=4000.0)

    def test_value_decrease(self):
        """5700 on 1 April, worth 2850: half of it is a loss, 50 a month from then on"""
        asset = self.running()
        self.post(asset, date(2025, 2, 28))
        change = self.modify(
            asset, date(2025, 4, 1), value=2850.0, account_id=self.loss
        )
        move = change.move_id
        self.assertEqual((move.date, move.state), (date(2025, 4, 1), "posted"))
        self.assertEqual(self.books(self.loss), 2850.0)
        self.assertEqual(
            [amount for _day, amount in self.rows(asset)],
            [100.0] * 3 + [2850.0] + [50.0] * 57,
        )
        self.assertEqual((change.value_before, change.value_after), (5700.0, 2850.0))
        self.post(asset, date(2025, 5, 31))
        self.assertEqual(asset.value_residual, 2750.0)
        self.check(
            asset, days=(date(2025, 3, 31), date(2025, 4, 30), date(2025, 5, 31))
        )
        # and again, to nothing
        self.modify(asset, date(2025, 6, 1), value=0.0, account_id=self.loss)
        self.assertEqual(asset.state, "close")
        self.assertFalse(self.rows(asset, posted=False))
        self.check(asset, days=(date(2025, 6, 30),))

    def test_value_increase(self):
        """5700 on 1 April, worth 7410: 1710 more, 30 a month in an asset of its own"""
        asset = self.running()
        self.post(asset, date(2025, 3, 31))
        change = self.modify(
            asset, date(2025, 4, 1), value=7410.0, account_id=self.reserve
        )
        more = change.increase_asset_id
        self.assertEqual([amount for _day, amount in self.rows(asset)], [100.0] * 60)
        self.assertEqual([amount for _day, amount in self.rows(more)], [30.0] * 57)
        self.assertEqual(self.rows(more)[-1][0], date(2029, 12, 31))
        self.assertEqual((more.state, more.pan_increase_of_id), ("open", asset))
        self.assertEqual(self.books(self.reserve), -1710.0)
        self.assertEqual(
            self.env["account.asset"].search_count([("name", "like", "Press")]), 2
        )
        self.post(asset, date(2025, 6, 30))
        self.post(more, date(2025, 6, 30))
        self.check(
            asset, days=(date(2025, 3, 31), date(2025, 4, 30), date(2025, 6, 30))
        )
        # A pause, and a new end, are for both
        self.modify(asset, date(2025, 7, 1), "pause", date_resume=date(2026, 1, 1))
        self.assertEqual(self.rows(more)[-1][0], date(2030, 6, 30))
        self.modify(asset, date(2026, 1, 1), date_end=date(2027, 12, 31))
        self.assertEqual(self.rows(more)[-1][0], date(2027, 12, 31))
        self.check(asset)
        with self.refused("Undo it there"):
            more.pan_change_ids[0].action_undo()
        for _step in range(2):
            asset._pan_last_change().action_undo()
        self.assertEqual(self.rows(more)[-1][0], date(2029, 12, 31))
        self.assertEqual([amount for _day, amount in self.rows(more)], [30.0] * 57)
        self.check(asset)

    def test_no_cash_in_a_change(self):
        """What changes the value is not in the cash flow, unless a bank account paid it"""
        asset = self.running()
        bank = self.company_data["default_journal_bank"].default_account_id
        for month, value, account, no_cash in (
            (2, 9000.0, self.reserve, True),
            (3, 100.0, self.loss, True),
            (4, 500.0, bank, False),
        ):
            change = self.modify(
                asset, date(2025, month, 1), value=value, account_id=account
            )
            self.assertEqual(
                change.move_id.line_ids.mapped("pan_no_cash"), [no_cash] * 2
            )
        report = self.env.ref(
            "pan_accounting_statements.mis_report_cash_flow", raise_if_not_found=False
        )
        if not report:
            return
        instance = self.env["mis.report.instance"].create(
            {
                "name": "Cash",
                "report_id": report.id,
                "company_id": self.company.id,
                "comparison_mode": True,
                "period_ids": [
                    Command.create(
                        {
                            "name": "Changes",
                            "mode": "fix",
                            "manual_date_from": "2025-01-02",
                            "manual_date_to": "2025-12-31",
                        }
                    )
                ],
            }
        )
        flow = {
            row.kpi.name: next(iter(row.iter_cells())).val or 0
            for row in instance._compute_matrix().iter_rows()
            if not row.account_id
        }
        paid = self.books(bank)
        self.assertLess(paid, 0)
        self.assertEqual(
            [flow[name] for name in ("operating", "investing", "financing", "net")],
            [0, paid, 0, paid],
        )

    def test_upgrade_marks_older_changes(self):
        asset = self.running()
        change = self.modify(
            asset, date(2025, 2, 1), value=9000.0, account_id=self.reserve
        )
        items = change.move_id.line_ids
        items.sudo().pan_no_cash = False
        self.env.flush_all()
        path = "pan_accounting_asset_change/migrations/19.0.1.1.0/post-migrate.py"
        run_path(file_path(path))["migrate"](self.env.cr, "19.0.1.0.0")
        self.env.invalidate_all()
        marked = self.env["account.move.line"].search([("pan_no_cash", "=", True)])
        self.assertEqual(
            marked
            & self.env["account.move.line"].search(
                [("company_id", "=", self.company.id)]
            ),
            items,
        )

    def test_degressive(self):
        """40% of what is left, each year from January"""
        asset = self.running(
            date(2025, 1, 1),
            5,
            10000.0,
            method="degressive",
            method_progress_factor=0.4,
            method_period="year",
        )
        self.post(asset, date(2025, 12, 31))
        self.assertEqual(asset.value_residual, 6000.0)
        self.modify(asset, date(2026, 1, 1), value=5000.0, account_id=self.loss)
        self.assertEqual(
            [amount for _day, amount in self.rows(asset)],
            [4000.0, 1000.0, 2000.0, 1200.0, 720.0, 1080.0],
        )
        self.modify(asset, date(2026, 7, 1), "pause", date_resume=date(2027, 7, 1))
        self.assertEqual(
            self.rows(asset)[2:],
            [
                (date(2026, 6, 30), 1000.0),
                (date(2027, 12, 31), 1000.0),
                (date(2028, 12, 31), 1200.0),
                (date(2029, 12, 31), 720.0),
                (date(2030, 12, 31), 1080.0),
            ],
        )
        self.check(asset)

    def test_number_of_depreciations(self):
        asset = self.running(date(2025, 1, 15), 12, 1200.0, method_time="number")
        self.modify(asset, date(2025, 7, 1), "pause", date_resume=date(2025, 9, 1))
        self.assertEqual([amount for _day, amount in self.rows(asset)], [100.0] * 12)
        self.assertEqual(self.rows(asset)[-1][0], date(2026, 2, 28))
        self.modify(asset, date(2025, 9, 1), months=12)
        self.assertEqual(
            self.rows(asset)[6:], [(day, 50.0) for day, _amount in self.rows(asset)[6:]]
        )
        self.assertEqual(asset.method_number, 18)
        self.check(asset)

    def test_no_prorata(self):
        """The first year is a whole one, also when it was bought in April"""
        asset = self.running(date(2025, 4, 1), prorata=False)
        self.assertEqual(self.rows(asset)[0], (date(2025, 4, 30), 400.0))
        self.modify(asset, date(2025, 5, 1), "pause", date_resume=date(2026, 1, 1))
        amounts = [amount for _day, amount in self.rows(asset)]
        self.assertEqual(amounts, [400.0] + [100.0] * 56)
        self.check(asset)

    # Refused, and undone ---------------------------------------------------------------

    def test_undo(self):
        for trail in (False, True):
            self.company.restrictive_audit_trail = trail
            asset = self.running(date(2025, 1, 1), 5, 6000.0, salvage_value=600.0)
            self.post(asset, date(2025, 3, 31))
            start = self.rows(asset)
            books = [self.books(a) for a in (self.fixed, self.loss, self.reserve)]
            fields = ["salvage_value", "method_number", "method_end", "state"]
            was = asset.read(fields)
            steps = (
                ("pause", {"resume": date(2025, 9, 14)}),
                ("reevaluate", {"value": 600.0, "account": self.loss}),
                (
                    "reevaluate",
                    {
                        "value": 9000.0,
                        "account": self.reserve,
                        "stop": date(2028, 3, 3),
                    },
                ),
                ("pause", {}),
            )
            for kind, vals in steps:
                asset._pan_modify(kind, date(2025, 4, 12), **vals)
                asset._pan_last_change().action_undo()
                self.assertEqual(self.rows(asset), start)
                self.assertEqual(asset.read(fields), was)
            asset._pan_modify("reevaluate", date(2025, 4, 12), salvage=0.0)
            asset._pan_modify("pause", date(2025, 5, 12))
            asset._pan_modify("resume", date(2025, 6, 12))
            first = asset.pan_change_ids.sorted("id")[-3]
            with self.refused("Undo that first"):
                first.action_undo()
            for _step in range(3):
                asset._pan_last_change().action_undo()
            self.assertEqual(self.rows(asset), start)
            self.assertEqual(asset.read(fields), was)
            self.assertFalse(asset.pan_increase_ids)
            self.assertEqual(
                books, [self.books(a) for a in (self.fixed, self.loss, self.reserve)]
            )
            self.assertEqual(set(asset.pan_change_ids.mapped("state")), {"undone"})
            asset.with_user(self.manager).set_to_draft()

    def test_undo_when_the_part_before_is_posted(self):
        asset = self.running()
        self.post(asset, date(2025, 2, 28))
        self.modify(asset, date(2025, 3, 10), "pause", date_resume=date(2025, 5, 1))
        self.post(asset, date(2025, 3, 31))
        asset._pan_last_change().action_undo()
        self.assertEqual(
            self.rows(asset)[1:5],
            [
                (date(2025, 2, 28), 100.0),
                (date(2025, 3, 9), 29.03),
                (date(2025, 3, 31), 70.97),
                (date(2025, 4, 30), 100.0),
            ],
        )
        self.check(asset)

    def test_no_undo_after_posting(self):
        asset = self.running()
        self.modify(asset, date(2025, 2, 1), value=1180.0, account_id=self.loss)
        self.post(asset, date(2025, 2, 28))
        with self.refused("Take that back first"):
            asset._pan_last_change().action_undo()
        line = asset.depreciation_line_ids.filtered(
            lambda ln: ln.line_date == date(2025, 2, 28)
        )
        line.with_user(self.manager).unlink_move()
        # the button on the line of the decrease does the same
        taken = asset.depreciation_line_ids.filtered("pan_change_id")
        taken.with_user(self.manager).unlink_move()
        self.assertEqual([amount for _day, amount in self.rows(asset)], [100.0] * 60)
        self.assertEqual(self.books(self.loss), 0.0)

    def test_entry_of_a_change(self):
        """Not taken back behind the asset"""
        asset = self.running()
        for value, account in ((3000.0, self.loss), (9000.0, self.reserve)):
            move = self.modify(
                asset, date(2025, 2, 1), value=value, account_id=account
            ).move_id.with_user(self.manager)
            for act in (
                lambda move=move: move.button_draft(),
                lambda move=move: move.with_context(force_delete=True).unlink(),
                lambda move=move: (
                    self.env["account.move.reversal"]
                    .with_context(active_model="account.move", active_ids=move.ids)
                    .create({"journal_id": move.journal_id.id})
                    .reverse_moves()
                ),
            ):
                with self.assertRaises(UserError):
                    act()
            asset._pan_last_change().action_undo()

    def test_not_in_a_locked_period(self):
        asset = self.running(date(2025, 1, 1), method_period="quarter")
        for field in ("fiscalyear_lock_date", "hard_lock_date"):
            self.company[field] = date(2025, 1, 31)
            for kind in ("pause", "reevaluate"):
                with self.refused("locked"):
                    asset._pan_modify(kind, date(2025, 1, 31))
        # January is not a line of its own yet: booked on the first open day
        asset._pan_modify(
            "reevaluate", date(2025, 2, 1), value=3000.0, account=self.loss
        )
        self.post(asset, date(2025, 2, 28))
        self.assertEqual(
            sorted(self.rows(asset, posted=True)),
            [(date(2025, 2, 1), 100.0), (date(2025, 2, 1), 2900.0)],
        )
        moves = asset.depreciation_line_ids.move_id
        self.assertEqual(set(moves.mapped("date")), {date(2025, 2, 1)})
        self.check(asset)
        self.company.fiscalyear_lock_date = date(2025, 2, 28)
        with self.refused("locked"):
            asset._pan_last_change().action_undo()

    def test_refused(self):
        asset = self.running(date(2025, 2, 1))
        self.post(asset, date(2025, 3, 31))
        for kind, day, vals, text in (
            ("pause", date(2025, 3, 31), {}, "posted up to"),
            ("pause", date(2025, 1, 1), {}, "starts on"),
            ("pause", date(2025, 5, 1), {"resume": date(2025, 5, 1)}, "Resume after"),
            ("pause", date(2035, 5, 1), {}, "Nothing is left"),
            ("resume", date(2025, 5, 1), {}, "not on hold"),
            ("reevaluate", date(2025, 5, 1), {}, "Nothing changes"),
            ("reevaluate", date(2025, 5, 1), {"value": 1.0}, "counterpart"),
            (
                "reevaluate",
                date(2025, 5, 1),
                {"stop": date(2025, 4, 30)},
                "ending date",
            ),
            ("reevaluate", date(2025, 5, 1), {"value": -1.0}, "between"),
        ):
            with self.subTest(text), self.refused(text):
                asset._pan_modify(kind, day, **vals)
        self.modify(asset, date(2025, 5, 1), "pause", date_resume=date(2025, 6, 1))
        with self.refused("was changed on"):
            asset._pan_modify("pause", date(2025, 4, 15))
        with self.refused("was modified"):
            asset.with_user(self.manager).set_to_draft()

    def test_two_windows(self):
        """The second one was opened before the first was confirmed"""
        asset = self.running()
        Wizard = self.env["pan.asset.modify"].with_user(self.bookkeeper)
        first, second = (
            Wizard.create({"asset_id": asset.id, "date": date(2025, 2, 1)})
            for _n in range(2)
        )
        first.action_modify()
        with self.refused("in the meantime"):
            second.action_modify()

    def test_a_change_has_no_form(self):
        """A click on a row opened a form that Odoo makes itself"""
        arch = etree.fromstring(
            self.env["account.asset"].get_view(view_type="form")["arch"]
        )
        [field] = arch.xpath("//field[@name='pan_change_ids']")
        self.assertEqual(field.find("list").get("no_open"), "1")
        self.assertEqual(field.find("kanban").get("can_open"), "0")

    @freeze_time("2025-06-15")
    def test_the_window(self):
        asset = self.running()
        self.post(asset, date(2025, 3, 31))
        form = Form(
            self.env["pan.asset.modify"]
            .with_user(self.bookkeeper)
            .with_context(default_asset_id=asset.id)
        )
        self.assertEqual(form.date, date(2025, 6, 15))
        form.change_type = "reevaluate"
        form.date = date(2025, 7, 1)
        self.assertEqual((form.months, form.date_end), (54, date(2029, 12, 31)))
        self.assertEqual((form.book_value, form.value), (5400.0, 5400.0))
        form.months = 12
        self.assertEqual(form.date_end, date(2026, 6, 30))
        form.date_end = date(2027, 6, 30)
        self.assertEqual(form.months, 24)
        form.value = 5000.0
        self.assertEqual((form.decrease, form.increase), (400.0, 0.0))
        form.value = 5500.0
        self.assertEqual((form.decrease, form.increase), (0.0, 100.0))

    # Disposal, the bill ------------------------------------------------------------------

    def dispose(self, asset, day, sale=0.0):
        action = asset.with_user(self.manager).remove()
        wizard = (
            self.env[action["res_model"]]
            .with_user(self.manager)
            .with_context(**action["context"])
            .create(
                {
                    "date_remove": day,
                    "sale_value": sale,
                    "posting_regime": "gain_loss_on_sale",
                    "account_plus_value_id": self.gain.id,
                    "account_min_value_id": self.loss.id,
                    "account_sale_id": self.contra.id,
                }
            )
        )
        moves = self.env["account.move"].search(wizard.remove()["domain"])
        moves.action_post()
        return moves

    def test_disposal_after_a_pause(self):
        """Resumed on 10 June, gone on 20 June: 10 of 21 days of 70.97"""
        asset = self.running()
        self.post(asset, date(2025, 2, 28))
        self.modify(asset, date(2025, 3, 10), "pause", date_resume=date(2025, 6, 10))
        self.post(asset, date(2025, 3, 31))
        self.dispose(asset, date(2025, 6, 20))
        self.assertEqual(self.rows(asset)[-1], (date(2025, 6, 19), 33.8))
        self.assertEqual(self.books(self.loss), 6000 - 229.03 - 33.8)
        self.assertEqual(self.books(self.fixed), 0.0)
        self.assertEqual(self.books(self.profile.account_depreciation_id), 0.0)

    def test_disposal_on_hold(self):
        asset = self.running()
        self.post(asset, date(2025, 2, 28))
        self.modify(asset, date(2025, 3, 1), "pause")
        self.dispose(asset, date(2025, 8, 20), 6000.0)
        self.assertEqual(self.books(self.gain), -200.0)
        self.assertEqual(self.books(self.fixed), 0.0)
        self.assertEqual(asset.state, "removed")
        # and taken back: still on hold, and it can go on
        line = asset.depreciation_line_ids.filtered(lambda ln: ln.type == "remove")
        line.with_user(self.manager).unlink_move()
        self.assertEqual((asset.state, asset.pan_on_hold), ("open", True))
        self.modify(asset, date(2025, 9, 1))
        self.assertEqual([amount for _day, amount in self.rows(asset)], [100.0] * 60)
        self.check(asset)

    def test_disposal_after_a_decrease(self):
        asset = self.running(salvage_value=60.0, value=6060.0)
        self.modify(asset, date(2025, 2, 10), value=2888.0, account_id=self.loss)
        self.post(asset, date(2025, 2, 10))
        lost = self.books(self.loss)
        day = date(2025, 2, 20)
        # 2828 over 19 of 28 days and 58 months; 10 of these days are over
        share = Decimal(2828) * 10 / 28 / (Decimal(19) / 28 + 58)
        self.dispose(asset, day)
        self.assertAlmostEqual(
            self.books(self.loss) - lost, float(Decimal(2888) - share), 2
        )
        self.assertEqual(self.books(self.fixed), 0.0)
        self.assertEqual(self.books(self.profile.account_depreciation_id), 0.0)

    def test_disposal_with_an_increase(self):
        """Both go. 5600 and 1400 are left, sold for 6300: each a loss of a tenth"""
        asset = self.running()
        self.post(asset, date(2025, 4, 30))
        more = self.modify(
            asset, date(2025, 5, 1), value=7000.0, account_id=self.reserve
        ).increase_asset_id
        moves = self.dispose(asset, date(2025, 5, 1), 6300.0)
        self.assertEqual(len(moves), 2)
        self.assertEqual({asset.state, more.state}, {"removed"})
        self.assertEqual(self.books(self.loss), 700.0)
        self.assertEqual(self.books(self.gain), 0.0)
        self.assertEqual(self.books(self.contra), 300.0)
        self.assertEqual(self.books(self.fixed), 0.0)
        self.assertEqual(self.books(self.profile.account_depreciation_id), 0.0)

    def test_disposal_taken_back(self):
        """Removed halfway a month and taken back: the plan goes on as it was"""
        asset = self.running()
        self.modify(asset, date(2025, 2, 1), "pause", date_resume=date(2025, 4, 1))
        self.post(asset, date(2025, 1, 31))
        self.dispose(asset, date(2025, 4, 16))
        for line in asset.depreciation_line_ids.filtered(
            lambda ln: ln.type == "remove"
        ):
            line.with_user(self.manager).unlink_move()
        self.assertEqual(
            self.rows(asset)[:4],
            [
                (date(2025, 1, 31), 100.0),
                (date(2025, 4, 15), 50.0),
                (date(2025, 4, 30), 50.0),
                (date(2025, 5, 31), 100.0),
            ],
        )
        self.check(asset)

    def machine(self, day=date(2025, 1, 1), kind="in_invoice"):
        self.fixed.asset_profile_id = self.profile.copy({"open_asset": False})
        return self.env["account.move"].create(
            {
                "move_type": kind,
                "partner_id": self.partner_a.id,
                "invoice_date": day,
                "date": day,
                "invoice_line_ids": [
                    Command.create(
                        {
                            "name": "Drill",
                            "price_unit": 600.0,
                            "tax_ids": [],
                            "account_id": self.fixed.id,
                        }
                    )
                ],
            }
        )

    def reverse(self, bill):
        wizard = (
            self.env["account.move.reversal"]
            .with_context(active_model="account.move", active_ids=bill.ids)
            .create({"journal_id": bill.journal_id.id, "date": date(2025, 2, 1)})
        )
        wizard.refund_moves()
        wizard.new_move_ids.action_post()
        return wizard.new_move_ids

    def test_credit_note_on_the_bill(self):
        """The bill cannot go back to draft under an asset that runs. The credit note is
        an asset below zero, that can be changed as well."""
        bill = self.machine()
        bill.action_post()
        asset = bill.invoice_line_ids.asset_id
        asset.write({"method_period": "month", "method_number": 1, "prorata": True})
        asset.compute_depreciation_board()
        asset.validate()
        asset = asset.with_user(self.bookkeeper)
        asset._pan_modify(
            "reevaluate", date(2025, 2, 1), value=300.0, account=self.loss
        )
        rows = self.rows(asset)
        with self.refused("draft"):
            bill.button_draft()
        self.assertEqual(self.rows(asset), rows)

        less = self.reverse(bill).invoice_line_ids.asset_id
        self.assertEqual(less.purchase_value, -600.0)
        self.assertEqual(self.rows(asset), rows)
        less.write({"method_period": "month", "method_number": 1, "prorata": True})
        less.compute_depreciation_board()
        less.validate()
        less = less.with_user(self.bookkeeper)
        less._pan_modify("pause", date(2025, 3, 1), resume=date(2025, 5, 1))
        self.assertEqual([amount for _day, amount in self.rows(less)], [-50.0] * 12)
        less._pan_modify(
            "reevaluate", date(2025, 5, 1), value=-250.0, account=self.loss
        )
        amounts = [amount for _day, amount in self.rows(less)]
        self.assertEqual(amounts[:2], [-50.0, -300.0])
        self.assertEqual({amount for amount in amounts[2:]}, {-22.72, -22.73})
        self.check(asset, less)

        asset._pan_last_change().action_undo()
        asset.with_user(self.manager).set_to_draft()
        bill.button_draft()
        self.assertFalse(asset.exists())

    # Rights ------------------------------------------------------------------------------

    def test_rights(self):
        asset = self.running()
        change = self.modify(asset, date(2025, 2, 1), value=1.0, account_id=self.loss)
        for user in (self.invoicing, self.stranger):
            with self.assertRaises(AccessError):
                change.with_user(user).action_undo()
            with self.assertRaises(AccessError):
                asset.with_user(user)._pan_modify("pause", date(2025, 3, 1))
            with self.assertRaises(AccessError):
                self.env["pan.asset.modify"].with_user(user).create(
                    {"asset_id": asset.id, "date": date(2025, 3, 1)}
                ).action_modify()
        self.assertTrue(change.with_user(self.invoicing).read(["note"]))
        with self.assertRaises(AccessError):
            change.with_user(self.stranger).read(["note"])
        for user in (self.bookkeeper, self.manager):
            with self.assertRaises(AccessError):
                change.with_user(user).write({"value_after": 2.0})
        reader = self.user_of(self.company, "readonly")
        self.assertTrue(change.with_user(reader).read(["note"]))

    def test_copy(self):
        asset = self.running()
        self.modify(asset, date(2025, 2, 1), "pause")
        copy = asset.copy()
        self.assertFalse(copy.pan_change_ids or copy.pan_on_hold or copy.pan_schedule)

    def test_night(self):
        """The job posts what is due, and nothing of an asset on hold"""
        asset = self.running()
        self.modify(asset, date(2025, 2, 1), "pause")
        self.env["account.asset.compute"].with_user(self.bookkeeper).create(
            {"date_end": date(2025, 12, 31)}
        ).asset_compute()
        self.assertEqual(self.rows(asset), [(date(2025, 1, 31), 100.0)])
        self.assertTrue(asset.depreciation_line_ids[-1].move_id)

    def test_branch(self):
        """A branch with the accounts and the lock date of its parent"""
        branch = self.env["res.company"].create(
            {"name": "Branch", "parent_id": self.company.id}
        )
        self.cr.precommit.run()
        env = self.env(
            context={
                **self.env.context,
                "allowed_company_ids": [branch.id, self.company.id],
            }
        )
        self.env.user.company_ids |= branch
        asset = env["account.asset"].create(
            {
                "name": "Of the branch",
                "company_id": branch.id,
                "profile_id": self.profile.id,
                "purchase_value": 1200.0,
                "date_start": date(2025, 1, 1),
            }
        )
        asset.compute_depreciation_board()
        asset.validate()
        change = asset._pan_modify(
            "reevaluate", date(2025, 3, 1), value=500.0, account=self.loss
        )
        self.assertEqual(
            (change.company_id, change.move_id.company_id), (branch, branch)
        )
        self.assertEqual(sum(a for _day, a in self.rows(asset)), 1200.0)
        self.company.hard_lock_date = date(2025, 3, 31)
        with self.refused("locked"):
            asset._pan_modify("pause", date(2025, 3, 15))

    def test_window_about_another_company(self):
        """The value of an asset is not for who has no access to its company"""
        asset = self.running()
        Modify = self.env["pan.asset.modify"].with_user(self.stranger)
        vals = {"asset_id": asset.id, "date": date(2026, 1, 1)}
        with self.assertRaises(AccessError):
            Modify.create(vals)
        with self.assertRaises(AccessError):
            Modify.with_context(default_asset_id=asset.id).create(
                {"date": vals["date"]}
            )
        with self.assertRaises(AccessError):
            Modify.onchange(vals, ["asset_id"], {"book_value": {}, "asset_id": {}})
        own = Modify.with_user(self.bookkeeper).create(vals)
        self.assertEqual(own.book_value, 4800)
