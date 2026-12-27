# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from datetime import date

from odoo import Command

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

DAY = date(2026, 5, 10)
TYPES = (
    "asset_receivable asset_cash asset_current asset_prepayments asset_fixed "
    "asset_non_current liability_payable liability_credit_card liability_current "
    "liability_non_current equity equity_unaffected income income_other expense "
    "expense_direct_cost expense_depreciation expense_other"
).split()


class StatementsCommon(AccountTestInvoicingCommon):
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
