# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import fields, models
from odoo.tools import SQL


class PanBudgetReport(models.Model):
    _inherit = "pan.budget.report"

    _depends = {
        "res.partner": ["tz"],
        "purchase.order": [
            "name",
            "state",
            "date_approve",
            "company_id",
            "currency_id",
            "currency_rate",
        ],
        "account.move": ["reversed_entry_id", "currency_id", "move_type", "state"],
        "purchase.order.line": [
            "analytic_distribution",
            "product_qty",
            "price_subtotal",
            "pan_budget_cost",
            "pan_budget_account_id",
        ],
        "account.move.line": [
            "quantity",
            "price_subtotal",
            "product_uom_id",
            "purchase_line_id",
        ],
    }

    source = fields.Selection(
        selection_add=[("ordered", "Ordered, not billed"), ("achieved",)]
    )

    def _pan_queries(self):
        return [
            *super()._pan_queries(),
            self._pan_ordered(3, self._pan_order_joins(), SQL("TRUE")),
            # OCA's budget lines on ledger accounts, without an analytic account.
            self._pan_ordered(
                4, SQL("CROSS JOIN (SELECT 1.0 AS share) dist"), SQL("FALSE")
            ),
            *(
                self._pan_downpayments(5, accounts)
                for accounts in self._pan_analytic_joins()
            ),
        ]

    def _pan_order_sign(self):
        """Costs are negative where revenue is positive."""
        return SQL("(CASE bu.budget_type WHEN 'expense' THEN 1 ELSE -1 END)")

    def _pan_order_joins(self):
        """The part of an order line whose shares name every account of the budget line."""
        return SQL(
            """
            JOIN LATERAL (
                SELECT SUM(entry.value::numeric) / 100 AS share
                  FROM jsonb_each_text(pol.analytic_distribution) entry
                 WHERE %s
            ) dist ON dist.share IS NOT NULL
            """,
            SQL(" AND ").join(
                SQL(
                    "(bl.%s IS NULL OR bl.%s::text = ANY(string_to_array(entry.key, ',')))",
                    column,
                    column,
                )
                for column in map(SQL.identifier, self._pan_plan_columns())
            ),
        )

    def _pan_ordered(self, kind, distribution, analytic):
        day = SQL(
            """(po.date_approve AT TIME ZONE 'UTC'
                AT TIME ZONE COALESCE(pop.tz, 'UTC'))::date"""
        )
        return self._pan_select(
            kind,
            "ordered",
            source_id=SQL("pol.id"),
            date=day,
            name=SQL("CONCAT_WS(' ', po.name, pol.name)"),
            account=SQL("pol.pan_budget_account_id"),
            partner=SQL("po.partner_id"),
            res_model="purchase.order",
            res_id=SQL("po.id"),
            committed=SQL(
                "ROUND(cost.amount * dist.share, cu.decimal_places) * %s",
                self._pan_order_sign(),
            ),
            joins=SQL(
                """
                JOIN res_currency cu ON cu.id = co.currency_id
                JOIN purchase_order po ON po.state = 'purchase' AND %(company)s
                JOIN res_company poc ON poc.id = po.company_id
                JOIN res_partner pop ON pop.id = poc.partner_id
                JOIN purchase_order_line pol ON pol.order_id = po.id
                 AND pol.display_type IS NULL AND NOT COALESCE(pol.is_downpayment, FALSE)
                 AND pol.product_qty != 0
                LEFT JOIN uom_uom pou ON pou.id = pol.product_uom_id
                LEFT JOIN account_account ga ON ga.id = pol.pan_budget_account_id
                %(distribution)s
                CROSS JOIN LATERAL (
                    -- Drafts are not achieved yet, so here they are not billed yet.
                    SELECT COALESCE(SUM(
                        aml.quantity * COALESCE(amu.factor / NULLIF(pou.factor, 0), 1)
                        * CASE WHEN am.move_type != 'in_refund' THEN 1
                               WHEN %(only_price)s THEN 0 ELSE -1 END
                    ), 0) AS quantity
                      FROM account_move_line aml
                      JOIN account_move am ON am.id = aml.move_id
                      JOIN res_currency amc ON amc.id = am.currency_id
                      LEFT JOIN uom_uom amu ON amu.id = aml.product_uom_id
                     WHERE aml.purchase_line_id = pol.id
                       AND am.move_type IN ('in_invoice', 'in_refund')
                       AND (am.state = 'posted' OR am.payment_state = 'invoicing_legacy')
                ) billed
                CROSS JOIN LATERAL (
                    SELECT COALESCE(pol.pan_budget_cost, pol.price_subtotal
                                      / NULLIF(po.currency_rate, 0))
                         * GREATEST(1 - billed.quantity / pol.product_qty, 0) AS amount
                ) cost
                """,
                company=self._pan_same_company(SQL("po.company_id")),
                only_price=self._pan_only_price(),
                distribution=distribution,
            ),
            where=SQL(
                """bu.budget_type != 'revenue' AND %s BETWEEN bl.date_from AND bl.date_to
                   AND cost.amount != 0 AND (bl.analytic_account_id IS NOT NULL) = %s
                   AND CASE WHEN bl.general_budget_id IS NOT NULL
                            THEN ga.id IN (SELECT account_id FROM account_budget_rel
                                            WHERE budget_id = bl.general_budget_id)
                            ELSE ga.id IS NULL OR ga.account_type LIKE 'expense%%' END""",
                day,
                analytic,
            ),
        )

    def _pan_only_price(self):
        """A credit note at another price than its bill and the order makes the bill cheaper:
        nothing went back. The same as `_pan_only_price` of a journal item."""
        return SQL(
            """COALESCE((
                SELECT BOOL_AND(ABS(aml.price_subtotal - aml.quantity
                    * COALESCE(amu.factor / NULLIF(billu.factor, 0), 1)
                    * bill.price_subtotal / bill.quantity) > 1.1 * amc.rounding)
                  FROM account_move_line bill
                  LEFT JOIN uom_uom billu ON billu.id = bill.product_uom_id
                 WHERE bill.move_id = am.reversed_entry_id
                   AND bill.purchase_line_id = pol.id AND bill.quantity != 0
            ), FALSE) AND (am.currency_id != po.currency_id OR ABS(aml.price_subtotal
                - aml.quantity * COALESCE(amu.factor / NULLIF(pou.factor, 0), 1)
                * pol.price_subtotal / pol.product_qty) > 1.1 * amc.rounding)"""
        )

    def _pan_downpayments(self, kind, accounts):
        """A down payment is billed, and its order still counts in full: once is enough."""
        return self._pan_select(
            kind,
            "ordered",
            source_id=SQL("item.id"),
            date=SQL("item.date"),
            name=SQL("CONCAT_WS(' ', po.name, item.name)"),
            account=SQL("aml.account_id"),
            partner=SQL("aml.partner_id"),
            res_model="purchase.order",
            res_id=SQL("po.id"),
            committed=SQL("-item.amount * %s", self._pan_sign()),
            joins=SQL(
                """
                JOIN account_analytic_line item ON %s
                 AND item.date BETWEEN bl.date_from AND bl.date_to
                JOIN account_move_line aml ON aml.id = item.move_line_id
                JOIN account_account ga ON ga.id = aml.account_id
                JOIN purchase_order_line pol ON pol.id = aml.purchase_line_id
                 AND pol.is_downpayment
                JOIN purchase_order po ON po.id = pol.order_id AND po.state = 'purchase'
                """,
                accounts,
            ),
            where=SQL(
                "aml.parent_state = 'posted' AND %s AND %s",
                self._pan_same_company(SQL("item.company_id")),
                self._pan_ledger_accounts(),
            ),
        )
