# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""Our grids are the ones of Community's own Belgian tax report."""

from datetime import date

from odoo.tests import TransactionCase, tagged

from ..models import grids


@tagged("post_install", "-at_install")
class TestGrids(TransactionCase):
    def test_same_as_community(self):
        """Every tax grid of the report, with its sign, and which ones carry over"""
        report = self.env.ref("l10n_be.tax_report_vat")
        found, carried = {}, set()
        for expression in report.line_ids.expression_ids:
            if expression.engine == "tax_tags":
                formula = expression.formula
                found[formula.lstrip("-")] = -1 if formula.startswith("-") else 1
            if expression.label.startswith("_carryover"):
                carried.add(expression.report_line_id.code)
        self.assertEqual(found, {tag: grid.sign for tag, grid in grids.TAGS.items()})
        self.assertEqual(
            {"".join(c for c in code if c.isdigit()) for code in carried},
            {code for code, grid in grids.GRIDS.items() if grid.carry},
        )

    def test_balance(self):
        self.assertEqual(grids.balance({"54": 100, "63": 5, "59": 30.1}), 74.9)
        self.assertEqual(grids.balance({"59": 30, "64": 1, "62": 1}), -32)

    def test_periods(self):
        self.assertEqual(
            grids.days_of(2028, "2m"), (date(2028, 2, 1), date(2028, 2, 29))
        )
        self.assertEqual(
            grids.days_of(2026, "4q"), (date(2026, 10, 1), date(2026, 12, 31))
        )
        self.assertEqual(grids.after(2026, "12m"), (2027, "1m"))
        self.assertEqual(grids.after(2026, "4q"), (2027, "1q"))
        self.assertEqual(grids.period_of(date(2026, 7, 1), "quarter"), (2026, "3q"))

    def test_deadlines(self):
        """The dates of circular 2025/C/6 for 2026 and 2027"""
        for year, period, day in (
            (2026, "1m", date(2026, 2, 20)),
            (2026, "5m", date(2026, 6, 22)),  # a Saturday
            (2027, "1m", date(2027, 2, 22)),
            (2026, "12m", date(2027, 1, 20)),
            (2025, "6m", date(2025, 7, 22)),  # Sunday, then the national holiday
            (2026, "2q", date(2026, 7, 25)),  # a Saturday, and it stays
            (2027, "1q", date(2027, 4, 25)),
            (2026, "4q", date(2027, 1, 25)),
        ):
            self.assertEqual(grids.deadline_of(year, period), day, (year, period))
