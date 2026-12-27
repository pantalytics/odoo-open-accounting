# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, fields, models
from odoo.tools import SQL

CONTEXT = ("pan_revaluation_date", "pan_revaluation_rate")


class AccountMoveLine(models.Model):
    _inherit = "account.move.line"

    # What was open on the day of the revaluation, not what is open now
    pan_open_currency = fields.Monetary(
        string="Open in Currency",
        currency_field="currency_id",
        compute="_compute_pan_open",
    )
    pan_open_booked = fields.Monetary(
        string="Booked Value",
        currency_field="company_currency_id",
        compute="_compute_pan_open",
    )
    pan_open_value = fields.Monetary(
        string="Value at Closing Rate",
        currency_field="company_currency_id",
        compute="_compute_pan_open",
    )
    pan_open_difference = fields.Monetary(
        string="Difference",
        currency_field="company_currency_id",
        compute="_compute_pan_open",
    )

    @api.depends(
        "amount_currency", "balance", "matched_debit_ids", "matched_credit_ids"
    )
    @api.depends_context(*CONTEXT)
    def _compute_pan_open(self):
        day = self.env.context.get("pan_revaluation_date")
        rate = self.env.context.get("pan_revaluation_rate")
        rows = self._pan_open_on(day, SQL("l.id IN %s", self._ids)) if day else []
        amounts = {row[0]: row[1:] for row in rows}
        for line in self:
            foreign, booked = amounts.get(line.id, (0, 0))
            value = line.company_currency_id.round(foreign / rate) if rate else booked
            line.pan_open_currency = foreign
            line.pan_open_booked = booked
            line.pan_open_value = value
            line.pan_open_difference = value - booked

    @api.model
    def _pan_open_on(self, day, where, key=SQL("l.id")):
        """[(*key, open in currency, open in company currency)] at the end of a day: the
        posted items up to that day, less what they were matched with up to that day."""
        for model in (
            "account.move.line",
            "account.partial.reconcile",
            "account.account",
            "res.company",
        ):
            self.env[model].flush_model()
        rows = self.env.execute_query(
            SQL(
                """
                SELECT %(key)s,
                       SUM(l.amount_currency - COALESCE(p.foreign_amount, 0)),
                       SUM(l.balance - COALESCE(p.amount, 0))
                  FROM account_move_line l
                  JOIN account_account a ON a.id = l.account_id
                  JOIN res_company c ON c.id = l.company_id
             LEFT JOIN LATERAL (
                       SELECT SUM(CASE WHEN r.debit_move_id = l.id
                                       THEN r.debit_amount_currency
                                       ELSE -r.credit_amount_currency END
                              ) AS foreign_amount,
                              SUM(CASE WHEN r.debit_move_id = l.id
                                       THEN r.amount ELSE -r.amount END) AS amount
                         FROM account_partial_reconcile r
                         JOIN account_move_line o
                           ON o.id = CASE WHEN r.debit_move_id = l.id
                                          THEN r.credit_move_id
                                          ELSE r.debit_move_id END
                        WHERE (r.debit_move_id = l.id OR r.credit_move_id = l.id)
                          AND r.max_date <= %(day)s AND o.parent_state = 'posted'
                       ) p ON TRUE
                 WHERE l.parent_state = 'posted' AND l.date <= %(day)s AND %(where)s
              GROUP BY %(key)s
                """,
                key=key,
                day=day,
                where=where,
            )
        )
        return [(*row[:-2], float(row[-2] or 0), float(row[-1] or 0)) for row in rows]
