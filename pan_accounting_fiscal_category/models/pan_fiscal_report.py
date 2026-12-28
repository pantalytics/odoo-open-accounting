# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import fields, models
from odoo.tools import SQL


class PanFiscalReport(models.Model):
    """Each posted item of a category, with the percentage of its own day"""

    _name = "pan.fiscal.report"
    _description = "Fiscal Categories Report"
    _auto = False
    _order = "date desc, id desc"
    _rec_name = "move_line_id"
    _depends = {
        "account.move.line": [
            "account_id",
            "balance",
            "company_id",
            "date",
            "move_id",
            "parent_state",
            "partner_id",
        ],
        "pan.fiscal.category": ["account_ids", "active", "company_id"],
        "pan.fiscal.rate": ["category_id", "date_from", "rate"],
        "res.company": ["parent_path"],
    }

    date = fields.Date(readonly=True)
    category_id = fields.Many2one("pan.fiscal.category", readonly=True)
    account_id = fields.Many2one("account.account", readonly=True)
    partner_id = fields.Many2one("res.partner", readonly=True)
    move_line_id = fields.Many2one(
        "account.move.line", string="Journal Item", readonly=True
    )
    move_id = fields.Many2one("account.move", string="Entry", readonly=True)
    company_id = fields.Many2one("res.company", readonly=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    rate = fields.Float(string="Not Deductible (%)", readonly=True, aggregator=None)
    amount = fields.Monetary(readonly=True)
    disallowed = fields.Monetary(string="Not Deductible", readonly=True)
    allowed = fields.Monetary(string="Deductible", readonly=True)

    @property
    def _table_query(self):
        """An income counts as less than zero. Category and company of a branch are those
        of the company it belongs to."""
        return SQL(
            """
            SELECT item.id AS id, item.id AS move_line_id, item.date, item.move_id,
                   item.account_id, item.partner_id, item.company_id,
                   category.id AS category_id,
                   COALESCE(rate.rate, 0) AS rate,
                   item.balance AS amount,
                   item.balance * COALESCE(rate.rate, 0) / 100 AS disallowed,
                   item.balance * (1 - COALESCE(rate.rate, 0) / 100) AS allowed
              FROM account_move_line item
              JOIN res_company company ON company.id = item.company_id
              JOIN pan_fiscal_category_account_rel rel ON rel.account_id = item.account_id
              JOIN pan_fiscal_category category
                ON category.id = rel.category_id AND category.active
               AND category.company_id = split_part(company.parent_path, '/', 1)::int
         LEFT JOIN LATERAL (
                   SELECT r.rate::numeric AS rate FROM pan_fiscal_rate r
                    WHERE r.category_id = category.id AND r.date_from <= item.date
                 ORDER BY r.date_from DESC LIMIT 1
                   ) rate ON TRUE
             WHERE item.parent_state = 'posted'
            """
        )

    def action_open_move(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "res_model": "account.move",
            "view_mode": "form",
            "res_id": self.move_id.id,
        }
