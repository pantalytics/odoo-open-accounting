# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import fields, models

JOURNAL = "[('type', '=', 'general')]"
ACCOUNT = "[('internal_group', 'in', ('income', 'expense'))]"


class ResCompany(models.Model):
    _inherit = "res.company"

    pan_revaluation_journal_id = fields.Many2one(
        "account.journal",
        string="Revaluation Journal",
        domain=JOURNAL,
        check_company=True,
    )
    pan_revaluation_income_account_id = fields.Many2one(
        "account.account",
        string="Unrealized Gains Account",
        domain=ACCOUNT,
        check_company=True,
    )
    pan_revaluation_expense_account_id = fields.Many2one(
        "account.account",
        string="Unrealized Losses Account",
        domain=ACCOUNT,
        check_company=True,
    )

    def _pan_revaluation_setting(self, name):
        """A branch has the chart of its parent, and these settings too. What is not
        filled in is the one of the realized differences."""
        self.ensure_one()
        root = self.root_id.sudo()
        core = {
            "journal": "currency_exchange_journal_id",
            "income_account": "income_currency_exchange_account_id",
            "expense_account": "expense_currency_exchange_account_id",
        }
        return (root[f"pan_revaluation_{name}_id"] or root[core[name]]).sudo(False)
