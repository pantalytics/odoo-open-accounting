# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""Transactions that are in the books twice, and the ones that are missing."""

from odoo import api, fields, models
from odoo.tools import SQL


class AccountBankStatementLine(models.Model):
    _inherit = "account.bank.statement.line"

    pan_possible_duplicate = fields.Boolean(
        string="Possible Duplicate",
        compute="_compute_pan_possible_duplicate",
        search="_search_pan_possible_duplicate",
    )

    def _compute_pan_possible_duplicate(self):
        found = self.search(
            [("id", "in", self.ids), ("pan_possible_duplicate", "=", True)]
        )
        for line in self:
            line.pan_possible_duplicate = line in found

    @api.model
    def _search_pan_possible_duplicate(self, operator, value):
        """The same journal, day and amount, and the same text, contact or account of the
        other side. The import and the bank connection know a transaction that comes
        again, but not one from a file of another kind, or one typed by hand."""
        if operator != "in":
            return NotImplemented
        self.env["account.bank.statement.line"].flush_model()
        self.env["account.move"].flush_model(["date", "state"])
        self.env["res.partner"].flush_model(["commercial_partner_id"])
        return [
            (
                "id",
                "in",
                SQL(
                    """(
            WITH line AS (
                SELECT l.id, l.journal_id, m.date, l.amount,
                       NULLIF(lower(regexp_replace(l.payment_ref, '\\s', '', 'g')), '')
                           AS text,
                       p.commercial_partner_id AS partner,
                       NULLIF(upper(regexp_replace(l.account_number, '\\W', '', 'g')), '')
                           AS account
                  FROM account_bank_statement_line l
                  JOIN account_move m ON m.id = l.move_id
             LEFT JOIN res_partner p ON p.id = l.partner_id
                 WHERE m.state != 'cancel' AND l.amount != 0
            )
            SELECT a.id FROM line a
              JOIN line b ON b.journal_id = a.journal_id AND b.date = a.date
                         AND b.amount = a.amount AND b.id != a.id
             WHERE a.text = b.text OR a.partner = b.partner OR a.account = b.account
                    )"""
                ),
            )
        ]


class AccountBankStatement(models.Model):
    _inherit = "account.bank.statement"

    pan_gap = fields.Monetary(
        string="Missing Before",
        compute="_compute_pan_gap",
        help="The starting balance less the ending balance of the statement before it, "
        "and less the transactions in between that are on no statement.",
    )

    @api.depends("balance_start", "is_valid")
    def _compute_pan_gap(self):
        self.pan_gap = 0
        invalid = self.filtered(lambda st: st.first_line_index and not st.is_valid)
        if not invalid:
            return
        self.env["account.bank.statement.line"].flush_model()
        self.flush_model()
        self.env.cr.execute(
            SQL(
                """SELECT s.id, before.balance_end_real + (
                          SELECT COALESCE(SUM(l.amount), 0)
                            FROM account_bank_statement_line l
                            JOIN account_move m ON m.id = l.move_id
                           WHERE l.journal_id = s.journal_id AND m.state = 'posted'
                             AND l.statement_id IS NULL
                             AND l.internal_index > before.first_line_index
                             AND l.internal_index < s.first_line_index)
                     FROM account_bank_statement s
                     JOIN LATERAL (
                          SELECT balance_end_real, first_line_index
                            FROM account_bank_statement b
                           WHERE b.journal_id = s.journal_id
                             AND b.first_line_index < s.first_line_index
                        ORDER BY b.first_line_index DESC LIMIT 1) before ON TRUE
                    WHERE s.id IN %s""",
                invalid._ids,
            )
        )
        expected = dict(self.env.cr.fetchall())
        for statement in invalid:
            if statement.id in expected:
                statement.pan_gap = statement.currency_id.round(
                    statement.balance_start - float(expected[statement.id])
                )


class AccountJournal(models.Model):
    _inherit = "account.journal"

    def open_invalid_statements_action(self):
        """Community opens the statements of every journal, right and wrong"""
        action = super().open_invalid_statements_action()
        action["domain"] = [("journal_id", "=", self.id)]
        action["context"] = {"search_default_invalid": True}
        return action

    def pan_open_duplicates(self):
        self.ensure_one()
        view = self.env.ref("pan_accounting.bank_statement_line_duplicate_tree")
        form = self.env.ref("account_statement_base.account_bank_statement_line_form")
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Possible Duplicates"),
            "res_model": "account.bank.statement.line",
            "views": [(view.id, "list"), (form.id, "form")],
            "search_view_id": (
                self.env.ref(
                    "account_statement_base.account_bank_statement_line_search"
                ).id,
                "search",
            ),
            "domain": [("journal_id", "=", self.id)],
            "context": {"search_default_possible_duplicate": True},
        }
