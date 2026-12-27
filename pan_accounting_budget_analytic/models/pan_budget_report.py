# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, fields, models
from odoo.tools import SQL

# A row belongs to a budget line and to a source: one number out of the two, small enough
# for the 53 bits of a browser.
KINDS = 8
SHIFT = 2**31


class PanBudgetReport(models.Model):
    """What is budgeted, and each journal item (and order) that counts for it."""

    _name = "pan.budget.report"
    _inherit = ["analytic.plan.fields.mixin"]
    _description = "Budget Report"
    _auto = False
    _order = "date desc, id desc"
    _rec_name = "name"

    _depends = {
        "crossovered.budget": ["name", "state", "budget_type", "company_id"],
        "crossovered.budget.lines": [
            "crossovered_budget_id",
            "analytic_account_id",
            "general_budget_id",
            "date_from",
            "date_to",
            "planned_amount",
        ],
        "account.analytic.line": ["amount", "date", "company_id", "move_line_id"],
        "account.move.line": ["balance", "date", "account_id", "parent_state"],
        "account.move": ["state", "name"],
        "account.account": ["account_type"],
    }

    account_id = fields.Many2one(readonly=True)
    budget_id = fields.Many2one("crossovered.budget", string="Budget", readonly=True)
    budget_line_id = fields.Many2one(
        "crossovered.budget.lines", string="Budget Line", readonly=True
    )
    budget_type = fields.Selection(
        selection=lambda self: (
            self.env["crossovered.budget"]._fields["budget_type"].selection
        ),
        readonly=True,
    )
    state = fields.Selection(
        selection=lambda self: (
            self.env["crossovered.budget"]._fields["state"].selection
        ),
        string="Status",
        readonly=True,
    )
    source = fields.Selection(
        selection=[("budget", "Budget"), ("achieved", "Achieved")],
        readonly=True,
    )
    general_budget_id = fields.Many2one(
        "account.budget.post", string="Budgetary Position", readonly=True
    )
    general_account_id = fields.Many2one(
        "account.account", string="Account", readonly=True
    )
    partner_id = fields.Many2one("res.partner", string="Partner", readonly=True)
    date = fields.Date(readonly=True)
    name = fields.Char(string="Description", readonly=True)
    res_model = fields.Char(readonly=True, export_string_translation=False)
    res_id = fields.Many2oneReference(
        model_field="res_model", readonly=True, export_string_translation=False
    )
    company_id = fields.Many2one("res.company", string="Company", readonly=True)
    currency_id = fields.Many2one("res.currency", string="Currency", readonly=True)
    budgeted = fields.Monetary(readonly=True)
    committed = fields.Monetary(readonly=True)
    achieved = fields.Monetary(readonly=True)

    @property
    def _table_query(self):
        return SQL(" UNION ALL ").join(self._pan_queries())

    def _pan_queries(self):
        """One query for each source. A module with another source adds its own."""
        items = SQL("item.date BETWEEN bl.date_from AND bl.date_to")
        return [
            self._pan_select(
                0,
                "budget",
                source_id=SQL("0"),
                date=SQL("bl.date_from"),
                name=SQL("bu.name"),
                account=SQL("NULL::integer"),
                partner=SQL("NULL::integer"),
                res_model="crossovered.budget",
                res_id=SQL("bu.id"),
                budgeted=SQL("bl.planned_amount"),
            ),
            *(
                self._pan_select(
                    1,
                    "achieved",
                    source_id=SQL("item.id"),
                    date=SQL("item.date"),
                    name=SQL("CONCAT_WS(' ', mv.name, NULLIF(item.name, mv.name))"),
                    account=SQL("aml.account_id"),
                    partner=SQL("aml.partner_id"),
                    res_model="account.move",
                    res_id=SQL("aml.move_id"),
                    # Revenue is positive on an analytic account, costs are negative.
                    achieved=SQL("item.amount * %s", self._pan_sign()),
                    joins=SQL(
                        """
                        JOIN account_analytic_line item ON %s AND %s
                        JOIN account_move_line aml ON aml.id = item.move_line_id
                        JOIN account_move mv ON mv.id = aml.move_id
                        JOIN account_account ga ON ga.id = aml.account_id
                        """,
                        accounts,
                        items,
                    ),
                    where=SQL(
                        "aml.parent_state = 'posted' AND %s AND %s",
                        self._pan_same_company(SQL("item.company_id")),
                        self._pan_ledger_accounts(),
                    ),
                )
                for accounts in self._pan_analytic_joins()
            ),
            # OCA's budget lines on ledger accounts, without an analytic account.
            self._pan_select(
                2,
                "achieved",
                source_id=SQL("item.id"),
                date=SQL("item.date"),
                name=SQL("CONCAT_WS(' ', mv.name, NULLIF(item.name, mv.name))"),
                account=SQL("item.account_id"),
                partner=SQL("item.partner_id"),
                res_model="account.move",
                res_id=SQL("item.move_id"),
                achieved=SQL("-item.balance * %s", self._pan_sign()),
                joins=SQL(
                    """
                    JOIN account_move_line item ON %s AND item.parent_state = 'posted'
                     AND item.account_id IN (
                         SELECT account_id FROM account_budget_rel
                          WHERE budget_id = bl.general_budget_id
                     )
                    JOIN account_move mv ON mv.id = item.move_id
                    """,
                    items,
                ),
                where=SQL(
                    "bl.analytic_account_id IS NULL AND %s",
                    self._pan_same_company(SQL("item.company_id")),
                ),
            ),
        ]

    def _pan_select(
        self,
        kind,
        source,
        source_id,
        date,
        name,
        account,
        partner,
        res_model,
        res_id,
        budgeted=SQL("0"),
        achieved=SQL("0"),
        committed=None,
        joins=SQL(),
        where=SQL("TRUE"),
    ):
        return SQL(
            """
            SELECT (bl.id::bigint * %(shift)s + %(source_id)s) * %(kinds)s + %(kind)s AS id,
                   %(plans)s,
                   bu.id AS budget_id,
                   bl.id AS budget_line_id,
                   bu.budget_type,
                   bu.state,
                   %(source)s AS source,
                   bl.general_budget_id,
                   %(account)s AS general_account_id,
                   %(partner)s AS partner_id,
                   %(date)s::date AS date,
                   %(name)s AS name,
                   %(res_model)s AS res_model,
                   %(res_id)s AS res_id,
                   bu.company_id,
                   co.currency_id,
                   (%(budgeted)s)::numeric AS budgeted,
                   (%(achieved)s)::numeric AS achieved,
                   (%(committed)s)::numeric AS committed
              FROM crossovered_budget_lines bl
              JOIN crossovered_budget bu ON bu.id = bl.crossovered_budget_id
              JOIN res_company co ON co.id = bu.company_id
              %(joins)s
             WHERE %(where)s
            """,
            shift=SHIFT,
            kinds=KINDS,
            kind=kind,
            source_id=source_id,
            plans=SQL(", ").join(
                SQL("bl.%s", SQL.identifier(name)) for name in self._pan_plan_columns()
            ),
            source=source,
            account=account,
            partner=partner,
            date=date,
            name=name,
            res_model=res_model,
            res_id=res_id,
            budgeted=budgeted,
            achieved=achieved,
            committed=achieved if committed is None else committed,
            joins=joins,
            where=where,
        )

    @api.model
    def _pan_plan_columns(self):
        lines = self.env["crossovered.budget.lines"]
        return [name for name in lines._get_plan_fnames() if name in self._fields]

    def _pan_sign(self):
        return SQL("(CASE bu.budget_type WHEN 'expense' THEN -1 ELSE 1 END)")

    def _pan_analytic_joins(self):
        """The conditions between a budget line and an analytic item: a query for each plan
        that is the first one filled in, so the database can look up by that account."""
        columns = [SQL.identifier(name) for name in self._pan_plan_columns()]
        for i, first in enumerate(columns):
            yield SQL(" AND ").join(
                [
                    SQL("bl.%s = item.%s", first, first),
                    *(SQL("bl.%s IS NULL", column) for column in columns[:i]),
                    *(
                        SQL(
                            "(bl.%s IS NULL OR bl.%s = item.%s)", column, column, column
                        )
                        for column in columns[i + 1 :]
                    ),
                ]
            )

    def _pan_same_company(self, company):
        """The books of a company hold those of its branches."""
        return SQL(
            """%s IN (SELECT branch.id FROM res_company branch
                       WHERE branch.parent_path LIKE co.parent_path || '%%')""",
            company,
        )

    def _pan_ledger_accounts(self):
        """The accounts of the budgetary position, or else revenue and expenses. Not the
        balance sheet: an asset would count when it is bought and when it is depreciated."""
        return SQL(
            """CASE WHEN bl.general_budget_id IS NOT NULL
                    THEN ga.id IN (SELECT account_id FROM account_budget_rel
                                    WHERE budget_id = bl.general_budget_id)
                    WHEN bu.budget_type = 'expense' THEN ga.account_type LIKE 'expense%%'
                    WHEN bu.budget_type = 'revenue' THEN ga.account_type LIKE 'income%%'
                    ELSE ga.account_type LIKE 'expense%%' OR ga.account_type LIKE 'income%%'
               END"""
        )

    def _check_account_id(self):
        return

    def action_open_source(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "res_model": self.res_model,
            "res_id": self.res_id,
            "view_mode": "form",
        }
