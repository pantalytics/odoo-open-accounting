# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from datetime import timedelta

from odoo import fields, models
from odoo.fields import Domain
from odoo.tools import SQL

from odoo.addons.mis_builder.models.accounting_none import AccountingNone


class MisReport(models.Model):
    _inherit = "mis.report"

    def _declare_and_compute_period(
        self, expression_evaluator, *args, locals_dict=None, **kwargs
    ):
        locals_dict = {} if locals_dict is None else locals_dict
        locals_dict["due_within"] = lambda days: self._pan_due_within(
            expression_evaluator, days
        )
        return super()._declare_and_compute_period(
            expression_evaluator, *args, locals_dict=locals_dict, **kwargs
        )

    def _pan_due_within(self, evaluator, days):
        """What customers still have to pay, less what vendors still have to be paid: what
        was open at the end of the column and is overdue then, or due within these days
        after it. A payment of after the column does not count. In the currency of the
        books, at the rate of the entry, as Receivable and Payable."""
        aep, model = evaluator.aep, evaluator.aml_model or "account.move.line"
        if not aep or model != "account.move.line":
            return AccountingNone
        more = evaluator.additional_move_line_filter or []
        # A match with an entry in draft counts when the report counts drafts
        states = ("posted",)
        if ("parent_state", "=", "posted") not in map(tuple, more):
            states += ("draft",)
        end = fields.Date.to_date(evaluator.date_to)
        last = end + timedelta(days=days)
        Item = self.env["account.move.line"].with_context(
            active_test=False, allowed_company_ids=aep.companies.ids
        )
        query = Item._search(
            Domain.AND(
                [
                    [
                        ("company_id", "in", aep.companies.ids),
                        (
                            "account_id.account_type",
                            "in",
                            ("asset_receivable", "liability_payable"),
                        ),
                        ("date", "<=", end),
                        "|",
                        ("date_maturity", "<=", last),
                        "&",
                        ("date_maturity", "=", False),
                        ("date", "<=", last),
                    ],
                    more,
                ]
            )
        )
        self.env["account.partial.reconcile"].flush_model()
        rows = self.env.execute_query(
            SQL(
                """SELECT l.company_id, SUM(l.balance - COALESCE((
                              SELECT SUM(CASE WHEN p.debit_move_id = l.id
                                              THEN p.amount ELSE -p.amount END)
                                FROM account_partial_reconcile p
                                JOIN account_move_line o ON o.id = CASE
                                     WHEN p.debit_move_id = l.id
                                     THEN p.credit_move_id ELSE p.debit_move_id END
                               WHERE (p.debit_move_id = l.id OR p.credit_move_id = l.id)
                                 AND p.max_date <= %(end)s
                                 AND o.parent_state IN %(states)s), 0))
                     FROM account_move_line l
                    WHERE l.id IN %(items)s
                 GROUP BY l.company_id""",
                end=end,
                states=states,
                items=query.subselect(),
            )
        )
        if not rows:
            return AccountingNone
        rates = aep._get_company_rates(end)
        return sum(float(amount) * rates[company][0] for company, amount in rows)
