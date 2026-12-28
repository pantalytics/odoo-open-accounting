# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, models
from odoo.tools import SQL


class AccountMoveLine(models.Model):
    _inherit = "account.move.line"

    @api.model
    def _pan_open_items(self, companies, day, where=SQL("TRUE")):
        """What was open at the end of a day: the item less what was matched with it up to
        that day. A payment of later does not count. Added up over an account this is its
        balance, because both sides of a match are on the same account.

        :return: [dict], also the items with nothing open left
        """
        self.env.flush_all()
        self.env.cr.execute(
            SQL(
                """SELECT l.id, l.move_id, l.account_id, l.partner_id, l.company_id,
                          l.date, COALESCE(l.date_maturity, l.date) AS date_due,
                          l.balance,
                          l.balance - COALESCE(d.amount, 0) + COALESCE(c.amount, 0)
                              AS open
                     FROM account_move_line l
                     JOIN account_account a ON a.id = l.account_id
                LEFT JOIN LATERAL (
                          SELECT SUM(p.amount) AS amount
                            FROM account_partial_reconcile p
                            JOIN account_move_line o ON o.id = p.credit_move_id
                           WHERE p.debit_move_id = l.id AND p.max_date <= %(day)s
                             AND o.parent_state = 'posted') d ON TRUE
                LEFT JOIN LATERAL (
                          SELECT SUM(p.amount) AS amount
                            FROM account_partial_reconcile p
                            JOIN account_move_line o ON o.id = p.debit_move_id
                           WHERE p.credit_move_id = l.id AND p.max_date <= %(day)s
                             AND o.parent_state = 'posted') c ON TRUE
                    WHERE l.parent_state = 'posted' AND l.date <= %(day)s
                      AND l.company_id IN %(companies)s AND %(where)s
                 ORDER BY l.date, l.id""",
                day=day,
                companies=companies._ids or (0,),
                where=where,
            )
        )
        return self.env.cr.dictfetchall()
