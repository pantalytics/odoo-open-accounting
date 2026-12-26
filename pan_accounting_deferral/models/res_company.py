# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, fields, models
from odoo.exceptions import ValidationError

# Words in the English name of an account, best first.
EXPENSE_WORDS = ("prepaid", "prepayment", "deferred", "accrued and deferred")
REVENUE_WORDS = ("deferred revenue", "deferred income", "unearned", "in advance")
# Accounts with such a name are for something else.
OTHER_WORDS = ("tax", "equity", "goods", "inventor", "rental", "leas", "salar", "wage")

JOURNAL = "[('type', '=', 'general')]"
EXPENSE_ACCOUNT = "[('account_type', 'in', ('asset_current', 'asset_prepayments'))]"
REVENUE_ACCOUNT = "[('account_type', '=', 'liability_current')]"


class ResCompany(models.Model):
    _inherit = "res.company"

    pan_deferral_journal_id = fields.Many2one(
        "account.journal",
        string="Deferral Journal",
        domain=JOURNAL,
        check_company=True,
    )
    pan_deferred_expense_account_id = fields.Many2one(
        "account.account",
        string="Deferred Expense Account",
        domain=EXPENSE_ACCOUNT,
        check_company=True,
    )
    pan_deferred_revenue_account_id = fields.Many2one(
        "account.account",
        string="Deferred Revenue Account",
        domain=REVENUE_ACCOUNT,
        check_company=True,
    )
    pan_deferral_method = fields.Selection(
        [("day", "Days"), ("month", "Months"), ("full_month", "Full Months")],
        string="Deferral Based On",
        default="month",
        required=True,
    )
    pan_deferral_generate = fields.Selection(
        [
            ("post", "On invoice and bill validation"),
            ("manual", "Manually and grouped"),
        ],
        string="Generate Deferral Entries",
        default="post",
        required=True,
    )

    @api.constrains(
        "pan_deferral_journal_id",
        "pan_deferred_expense_account_id",
        "pan_deferred_revenue_account_id",
    )
    def _check_pan_deferral_settings(self):
        for company in self.sudo():
            journal = company.pan_deferral_journal_id
            expense = company.pan_deferred_expense_account_id
            revenue = company.pan_deferred_revenue_account_id
            for record, wrong in (
                (journal, journal.type != "general"),
                (
                    expense,
                    expense.account_type not in ("asset_current", "asset_prepayments"),
                ),
                (revenue, revenue.account_type != "liability_current"),
            ):
                if record and wrong:
                    raise ValidationError(
                        self.env._(
                            "%s cannot be used for deferrals.", record.display_name
                        )
                    )

    def _pan_deferral_setting(self, name):
        """A branch has the chart of its parent, and these settings too."""
        self.ensure_one()
        value = self.root_id.sudo()[name]
        return value.sudo(False) if isinstance(value, models.BaseModel) else value

    def _pan_set_deferral_accounts(self):
        """Take what the chart has. What is not there stays empty: the first invoice with
        a start and an end date asks for it."""
        for company in self.filtered(lambda company: not company.parent_id):
            Account = (
                self.env["account.account"]
                .with_company(company)
                .with_context(lang="en_US")
            )
            mine = Account._check_company_domain(company)
            vals = {}

            def find(types, words, mine=mine, Account=Account):
                for word in words:
                    domain = [("account_type", "in", types), ("name", "ilike", word)]
                    domain += [("name", "not ilike", other) for other in OTHER_WORDS]
                    if account := Account.search([*mine, *domain], limit=1):
                        return account
                return Account

            if not company.pan_deferral_journal_id:
                vals["pan_deferral_journal_id"] = (
                    self.env["account.journal"]
                    .search(
                        [
                            *self.env["account.journal"]._check_company_domain(company),
                            ("type", "=", "general"),
                        ],
                        limit=1,
                    )
                    .id
                )
            if not company.pan_deferred_expense_account_id:
                account = find(("asset_prepayments", "asset_current"), EXPENSE_WORDS)
                vals["pan_deferred_expense_account_id"] = account.id
            if not company.pan_deferred_revenue_account_id:
                vals["pan_deferred_revenue_account_id"] = find(
                    ("liability_current",), REVENUE_WORDS
                ).id
            if vals := {key: value for key, value in vals.items() if value}:
                company.write(vals)
