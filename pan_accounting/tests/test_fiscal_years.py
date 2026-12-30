# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""A long year, a short year, a branch, and who may open the reports."""

from datetime import date

from odoo import Command
from odoo.tests import new_test_user, tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

REPORTS = ("pan_accounting.mis_instance_bs", "pan_accounting.mis_instance_pl")


@tagged("post_install", "-at_install")
class TestFiscalYears(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]

    def year(self, start, stop):
        return self.env["account.fiscal.year"].create(
            {
                "name": f"{start} {stop}",
                "date_from": start,
                "date_to": stop,
                "company_id": self.company.id,
            }
        )

    def columns(self, xmlid, day, company=None):
        self.env.invalidate_all()
        report = (
            self.env.ref(xmlid)
            .with_company(company or self.company)
            .with_context(mis_pivot_date=day)
        )
        found = {}
        for period in report.period_ids:
            if period.type == "fiscal_year":
                found[period.offset] = (str(period.date_from), str(period.date_to))
        return found

    def test_long_year(self):
        self.company.write({"fiscalyear_last_month": "6", "fiscalyear_last_day": 30})
        self.year("2024-07-01", "2025-12-31")
        columns = self.columns(REPORTS[1], date(2025, 11, 30))
        self.assertEqual(columns[0], ("2024-07-01", "2025-12-31"))
        self.assertEqual(columns[-1], ("2023-07-01", "2024-06-30"))

    def test_short_year(self):
        self.company.write({"fiscalyear_last_month": "6", "fiscalyear_last_day": 30})
        self.year("2025-01-01", "2025-06-30")
        columns = self.columns(REPORTS[1], date(2025, 9, 30))
        self.assertEqual(columns[0], ("2025-07-01", "2026-06-30"))
        self.assertEqual(columns[-1], ("2025-01-01", "2025-06-30"))
        self.assertEqual(
            self.columns(REPORTS[0], date(2025, 9, 30))[-1][1], "2025-06-30"
        )

    def test_step_both_ways(self):
        self.year("2024-07-01", "2025-12-31")
        step = self.company._pan_fiscal_year
        day = date(2025, 11, 30)
        self.assertEqual(step(day, 1)["date_from"], date(2026, 1, 1))
        self.assertEqual(step(day, -1)["date_to"], date(2024, 6, 30))
        self.assertEqual(step(day, -2)["date_to"], date(2023, 12, 31))

    def test_branch_has_the_year_of_its_parent(self):
        self.year("2024-07-01", "2025-12-31")
        self.company.child_ids = [
            Command.create({"name": "Branch", "country_id": self.company.country_id.id})
        ]
        branch = self.company.child_ids
        self.env.user.company_ids += branch
        self.env.cr.precommit.run()
        self.assertEqual(
            self.columns(REPORTS[1], date(2025, 11, 30), branch)[0],
            ("2024-07-01", "2025-12-31"),
        )
        user = new_test_user(
            self.env,
            login="pan_branch",
            groups="base.group_user,account.group_account_user",
            company_id=branch.id,
            company_ids=[Command.set(branch.ids)],
        )
        dates = branch.with_user(user).compute_fiscalyear_dates(date(2025, 11, 30))
        self.assertEqual(dates["date_from"], date(2024, 7, 1))

    def test_who_may_open_the_reports(self):
        """The auditor and the invoicing user got an error on the fiscal years."""
        for group in ("readonly", "invoice", "user", "manager"):
            user = new_test_user(
                self.env,
                login=f"pan_{group}",
                groups=f"base.group_user,account.group_account_{group}",
                company_id=self.company.id,
                company_ids=[Command.set(self.company.ids)],
            )
            env = self.env(user=user, context={"allowed_company_ids": self.company.ids})
            for xmlid in REPORTS:
                with self.subTest(group=group, report=xmlid):
                    self.env.invalidate_all()
                    env.ref(xmlid).preview()
                    matrix = env.ref(xmlid)._compute_matrix()
                    self.assertTrue(list(matrix.iter_rows()))
