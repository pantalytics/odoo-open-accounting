# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from datetime import date

from odoo.tests import tagged
from odoo.tests.common import BaseCase

from .. import rules


@tagged("post_install", "-at_install")
class TestOssRules(BaseCase):
    def test_quarters(self):
        self.assertEqual(rules.quarter_start(date(2026, 5, 31)), date(2026, 4, 1))
        self.assertEqual(rules.quarter_end(date(2026, 4, 1)), date(2026, 6, 30))
        self.assertEqual(rules.quarter_name(date(2026, 12, 31)), "Q4.2026")
        for quarter, due in (
            (date(2026, 1, 1), date(2026, 4, 30)),
            (date(2026, 4, 1), date(2026, 7, 31)),
            (date(2026, 7, 1), date(2026, 10, 31)),  # a Saturday, not moved
            (date(2026, 10, 1), date(2027, 1, 31)),  # a Sunday, not moved
        ):
            self.assertEqual(rules.due_date(quarter), due)

    def test_three_years(self):
        quarter = date(2023, 1, 1)  # due on 30 April 2023
        self.assertTrue(rules.may_correct(quarter, date(2026, 4, 30)))
        self.assertFalse(rules.may_correct(quarter, date(2026, 5, 1)))

    def test_reference(self):
        day = date(2026, 1, 1)
        for code, vat, reference in (
            ("NL", "NL000099998B57", "NL/000099998B57/Q1.2026"),
            ("GR", "EL123456783", "EL/123456783/Q1.2026"),
            ("BE", "be 0477.472.701", "BE/0477472701/Q1.2026"),
            ("DE", "123456788", "DE/123456788/Q1.2026"),
        ):
            self.assertEqual(rules.return_reference(code, vat, day), reference)

    def test_rates_have_a_date(self):
        for country, day, standard in (
            ("EE", date(2024, 12, 31), 22),
            ("EE", date(2025, 7, 1), 24),
            ("RO", date(2025, 7, 31), 19),
            ("RO", date(2025, 8, 1), 21),
            ("FI", date(2024, 8, 31), 24),
            ("FI", date(2024, 9, 1), 25.5),
            ("SK", date(2025, 1, 1), 23),
        ):
            self.assertEqual(rules.rates_on(country, day)[0], standard)
        self.assertEqual(len(rules.RATES), 27)
        for country, rows in rules.RATES.items():
            self.assertEqual(rows, sorted(rows), country)

    def test_standard_or_reduced(self):
        day = date(2026, 1, 1)
        self.assertTrue(rules.is_standard("DE", 19, day))
        self.assertFalse(rules.is_standard("DE", 7, day))
        # An old standard rate that is still used is no reduced one
        self.assertTrue(rules.is_standard("EE", 22, day))
        self.assertFalse(rules.is_known_rate("EE", 22, day))
        # A rate that only the map of a newer Odoo knows
        self.assertTrue(rules.is_known_rate("EE", 26, day, newest=26))
