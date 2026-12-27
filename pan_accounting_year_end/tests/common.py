# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from freezegun import freeze_time

from odoo import Command, fields

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

TODAY = "2026-03-15"


class YearEndCommon(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        clock = freeze_time(TODAY)
        clock.start()
        cls.addClassCleanup(clock.stop)
        cls.company = cls.env.company
        cls.receivable = cls.company_data["default_account_receivable"]
        cls.payable = cls.company_data["default_account_payable"]
        cls.revenue = cls.company_data["default_account_revenue"]
        cls.expense = cls.company_data["default_account_expense"]
        cls.bank = cls.company_data["default_journal_bank"].default_account_id
        cls.equity = cls.env["account.account"].create(
            {"name": "Reserves", "code": "300100", "account_type": "equity"}
        )
        cls.accrual = cls.env["account.account"].create(
            {
                "name": "Accruals",
                "code": "250100",
                "account_type": "liability_current",
            }
        )
        cls.customer, cls.other = cls.partner_a, cls.partner_b

    @classmethod
    def entry(cls, day, *lines, post=True, company=None, journal=None):
        """Each line: account, amount, and more fields"""
        company = company or cls.company
        journal = journal or cls.env["account.journal"].search(
            [("type", "=", "general"), ("company_id", "parent_of", company.id)],
            limit=1,
        )
        move = (
            cls.env["account.move"]
            .with_company(company)
            .create(
                {
                    "move_type": "entry",
                    "date": day,
                    "journal_id": journal.id,
                    "company_id": company.id,
                    "line_ids": [
                        Command.create(
                            {
                                "account_id": account.id,
                                "balance": amount,
                                "name": "line",
                                **(more[0] if more else {}),
                            }
                        )
                        for account, amount, *more in lines
                    ],
                }
            )
        )
        if post:
            move.action_post()
        return move

    def closing(self, day="2025-12-31", kind="year", **vals):
        return self.env["pan.closing"].create({"kind": kind, "day": day, **vals})

    def check(self, closing, code):
        closing.check_ids.invalidate_recordset()
        return closing.check_ids.filtered(lambda check: check.code == code)

    def sql(self, query, *args):
        self.env.flush_all()
        self.env.cr.execute(query, args)
        return self.env.cr.fetchall()

    def report(self, code, day="2025-12-31", **vals):
        return self.env["pan.year.report"].create(
            {"report": code, "date_to": day, **vals}
        )

    def rows(self, sheet, block=0, kind=None):
        """{first cell: the other cells}"""
        return {
            row[1][0]: row[1][1:]
            for row in sheet["blocks"][block]["rows"]
            if kind in (None, row[0])
        }

    def day(self, text):
        return fields.Date.to_date(text)
