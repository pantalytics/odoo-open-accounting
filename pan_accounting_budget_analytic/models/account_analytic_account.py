# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import models
from odoo.exceptions import UserError
from odoo.tools import SQL


class AccountAnalyticAccount(models.Model):
    _inherit = "account.analytic.account"

    def _update_accounts_in_analytic_lines(self, new_fname, current_fname, accounts):
        """An account that goes to another plan goes to another column, here as well."""
        super()._update_accounts_in_analytic_lines(new_fname, current_fname, accounts)
        if new_fname == current_fname:
            return
        lines = self.env["crossovered.budget.lines"].sudo()
        if lines.search_count(
            [(current_fname, "in", accounts.ids), (new_fname, "!=", False)], limit=1
        ):
            raise UserError(
                self.env._(
                    "There are budget lines with an analytic account of both plans."
                )
            )
        self.env.flush_all()
        self.env.cr.execute(
            SQL(
                "UPDATE crossovered_budget_lines SET %(new)s = %(old)s, %(old)s = NULL"
                " WHERE %(old)s = ANY(%(accounts)s)",
                new=SQL.identifier(new_fname),
                old=SQL.identifier(current_fname),
                accounts=accounts.ids,
            )
        )
        lines.invalidate_model()
