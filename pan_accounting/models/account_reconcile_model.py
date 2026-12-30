# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import models
from odoo.tools import SQL


class AccountReconcileModel(models.Model):
    _inherit = "account.reconcile.model"

    def _get_rules_query(self, bank_statement_lines, trigger="auto_reconcile"):
        """A rule for amounts between 10 and 50 never matched: OCA asks for an amount
        between 50 and 10, which is none."""
        query = super()._get_rules_query(bank_statement_lines, trigger=trigger)
        query._where_clauses = [
            SQL(
                clause.code.replace("BETWEEN", "BETWEEN SYMMETRIC"),
                *clause.params,
                to_flush=clause.to_flush,
            )
            if "BETWEEN" in clause.code
            else clause
            for clause in query._where_clauses
        ]
        return query


class AccountReconcileModelLine(models.Model):
    _inherit = "account.reconcile.model.line"

    def _get_amount_from_line(self, residual_balance, statement_line, currency):
        """A percentage of the bank line had the wrong sign on money that goes out, and
        was in the currency of the bank instead of the company's."""
        if self.amount_type != "percentage_st_line":
            return super()._get_amount_from_line(
                residual_balance, statement_line, currency
            )
        liquidity_lines = statement_line._seek_for_lines()[0]
        balance = sum(liquidity_lines.mapped("balance"))
        return currency.round(-balance * self.amount / 100.0)
