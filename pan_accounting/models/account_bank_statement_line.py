# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import models


class AccountBankStatementLine(models.Model):
    _inherit = "account.bank.statement.line"

    def _recompute_suspense_line(self, data, *args, **kwargs):
        """Two repairs of what OCA does when the user picks and drops items.

        Dropping an invoice in a foreign currency left its exchange difference behind.
        And a customer who pays more than the invoice: the rest goes to the customer's
        account, but Reconcile was switched off. That is for a rest without an account."""
        picked = {i for line in data for i in line.get("counterpart_line_ids") or ()}
        data = [
            line
            for line in data
            if not line.get("is_exchange_counterpart")
            or line.get("original_exchange_line_id") in picked
        ]
        res = super()._recompute_suspense_line(data, *args, **kwargs)
        suspense = self.journal_id.suspense_account_id.id
        if not res["can_reconcile"] and res["data"]:
            res["can_reconcile"] = all(
                line["account_id"][0] and line["account_id"][0] != suspense
                for line in res["data"]
            )
        return res
