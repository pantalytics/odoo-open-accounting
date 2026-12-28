# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, models
from odoo.exceptions import AccessError
from odoo.tools.translate import code_translations


class StatementCommon(models.AbstractModel):
    _inherit = "statement.common"

    @api.model
    def _get_report_values(self, docids, data=None):
        """OCA reads the items with SQL, for the ids in the address of the report. Whoever
        opens it has to be allowed to see invoices, this company and these contacts."""
        user = self.env.user
        if not (
            user.has_group("account.group_account_invoice")
            or user.has_group("account.group_account_readonly")
        ):
            raise AccessError(self.env._("Statements are for Accounting."))
        data["company_id"] = int(data["company_id"])
        data["partner_ids"] = [int(partner) for partner in data["partner_ids"]]
        if data["company_id"] not in user.company_ids.ids:
            raise AccessError(self.env._("Choose one of your own companies."))
        self.env["res.partner"].browse(data["partner_ids"]).check_access("read")
        values = super()._get_report_values(docids, data)
        months = data.get("aging_type") == "months"
        return {
            **values,
            "get_title": self._pan_title,
            "get_aging_buckets_title": self._pan_aging_title,
            "pan_bucket_labels": lambda partner: self._pan_bucket_labels(
                partner, months
            ),
        }

    def _pan_in_language(self, partner):
        """OCA hands the language of the contact over in a way that does nothing: its
        titles come in the language of the user."""
        return self.with_context(lang=partner.lang or self.env.lang)

    def _pan_title(self, partner, **words):
        _ = self._pan_in_language(partner).env._
        customer = words.get("account_type") == "asset_receivable"
        kind = words.get("line_type")
        if kind == "prior_lines":
            return _("Open on %(ending_date)s, in %(currency)s", **words)
        if kind == "ending_lines":
            return _("Still open on %(ending_date)s, in %(currency)s", **words)
        if words.get("starting_date"):
            if customer:
                return _(
                    "Statement from %(starting_date)s to %(ending_date)s, "
                    "in %(currency)s",
                    **words,
                )
            return _(
                "Vendor statement from %(starting_date)s to %(ending_date)s, "
                "in %(currency)s",
                **words,
            )
        if customer:
            return _("Statement up to %(ending_date)s, in %(currency)s", **words)
        return _("Vendor statement up to %(ending_date)s, in %(currency)s", **words)

    def _pan_aging_title(self, partner, **words):
        _ = self._pan_in_language(partner).env._
        return _("Aging on %(ending_date)s, in %(currency)s", **words)

    def _pan_bucket_labels(self, partner, months):
        _ = self._pan_in_language(partner).env._
        if months:
            return [
                _("Not Due"),
                _("1 Month"),
                _("2 Months"),
                _("3 Months"),
                _("4 Months"),
                _("Older"),
                _("Total"),
            ]
        return [
            _("Not Due"),
            _("1 - 30 Days"),
            _("31 - 60 Days"),
            _("61 - 90 Days"),
            _("91 - 120 Days"),
            _("Over 120 Days"),
            _("Total"),
        ]

    def _pan_with_branches(self, query, company_id):
        """A branch is the same legal entity: its invoices are on the statement of the
        company. OCA asks for one company, in five queries with the same words."""
        family = (
            self.env["res.company"].sudo().search([("id", "child_of", company_id)])
            & self.env.user.company_ids
        )
        ids = ", ".join(str(company) for company in sorted({company_id, *family.ids}))
        return query.replace(f"WHERE c.id = {company_id}", f"WHERE c.id IN ({ids})")

    def _pan_without_differences(self, query):
        """An exchange difference is an amount in the currency of the company, on an item
        in another currency: zero dollars. OCA prints its euros as dollars. On a statement
        in dollars it is nothing."""
        posted = "m.state IN ('posted')"
        assert posted in query
        return query.replace(
            posted,
            f"{posted} AND (l.currency_id = l.company_currency_id "
            "OR l.amount_currency != 0.0)",
        )

    def _show_buckets_sql_q3(self, company_id):
        return self._pan_with_branches(
            super()._show_buckets_sql_q3(company_id), company_id
        )


class OutstandingStatement(models.AbstractModel):
    _inherit = "report.partner_statement.outstanding_statement"

    def _display_outstanding_lines_sql_q3(self, sub, company_id):
        return self._pan_with_branches(
            super()._display_outstanding_lines_sql_q3(sub, company_id), company_id
        )


class ActivityStatement(models.AbstractModel):
    _inherit = "report.partner_statement.activity_statement"

    def _pan_payment_word(self):
        return code_translations.get_python_translations(
            "partner_statement", self.env.lang or "en_US"
        ).get("Payment", "Payment")

    def _pan_other_currency_sql(self, partners, date_start, date_end, account_type):
        """An invoice in dollars paid in euros is matched for an amount in each. The
        dollars are off the invoice and the euros off the payment on the day of the
        last of the two: a line in each currency, with the name of the other entry."""
        return self.env.cr.mogrify(
            """
            SELECT om.name AS move_id, l.partner_id, pr.max_date AS date,
                ARRAY[]::integer[] AS ids, '/' AS name,
                CASE WHEN oj.type IN ('bank', 'cash') THEN %(word)s
                    ELSE om.ref END AS case_ref,
                l.currency_id, l.company_id,
                CASE WHEN l.id = pr.credit_move_id
                    THEN pr.credit_amount_currency ELSE 0.0 END AS debit,
                CASE WHEN l.id = pr.debit_move_id
                    THEN pr.debit_amount_currency ELSE 0.0 END AS credit,
                pr.max_date AS date_maturity
            FROM account_partial_reconcile pr
            JOIN account_move_line l ON l.id IN (pr.debit_move_id, pr.credit_move_id)
            JOIN account_move_line o ON o.id = CASE WHEN l.id = pr.debit_move_id
                THEN pr.credit_move_id ELSE pr.debit_move_id END
            JOIN account_account aa ON aa.id = l.account_id
            JOIN account_move om ON om.id = o.move_id
            JOIN account_journal oj ON oj.id = om.journal_id
            WHERE l.partner_id IN %(partners)s
                AND l.parent_state = 'posted'
                AND aa.account_type = %(account_type)s
                AND aa.id NOT IN %(excluded)s
                AND pr.max_date BETWEEN %(date_start)s AND %(date_end)s
                AND l.currency_id != o.currency_id
                AND (NOT %(overdue)s
                    OR COALESCE(l.date_maturity, l.date) <= %(date_end)s)
            """,
            {
                "word": self._pan_payment_word(),
                "partners": partners,
                "account_type": account_type,
                "excluded": tuple(self.env.context.get("excluded_accounts_ids", []))
                or (-1,),
                "date_start": date_start,
                "date_end": date_end,
                "overdue": bool(self.env.context.get("show_only_overdue")),
            },
        ).decode()

    def _get_account_display_lines(
        self, company_id, partner_ids, date_start, date_end, account_type
    ):
        """The word OCA writes at a payment, in the language of the contact"""
        lines = super()._get_account_display_lines(
            company_id, partner_ids, date_start, date_end, account_type
        )
        word = self._pan_payment_word()
        for partner in self.env["res.partner"].browse(partner_ids):
            for line in lines[partner.id]:
                if line["name"] == "/" and line["ref"] == word:
                    line["ref"] = self._pan_in_language(partner).env._("Payment")
        return lines

    def _display_outstanding_lines_sql_q3(self, sub, company_id):
        return self._pan_with_branches(
            super()._display_outstanding_lines_sql_q3(sub, company_id), company_id
        )

    def _display_activity_lines_sql_q1(
        self, partners, date_start, date_end, account_type
    ):
        query = self._pan_without_differences(
            super()._display_activity_lines_sql_q1(
                partners, date_start, date_end, account_type
            )
        )
        other = self._pan_other_currency_sql(
            partners, date_start, date_end, account_type
        )
        return f"({query}) UNION ALL ({other})"

    def _display_activity_reconciled_lines_sql_q2(self, sub, date_end):
        """Without those in another currency: they are lines of their own, and OCA takes
        their euros off the dollars."""
        query = self._pan_without_differences(
            super()._display_activity_reconciled_lines_sql_q2(sub, date_end)
        )
        return query.replace(
            "AND m.state IN",
            "AND l.currency_id = (SELECT mine.currency_id FROM account_move_line mine "
            f"WHERE mine.id = {sub}.id) AND m.state IN",
        )

    def _initial_balance_sql_q1(self, partners, date_start, account_type):
        return self._pan_without_differences(
            super()._initial_balance_sql_q1(partners, date_start, account_type)
        )

    def _display_activity_lines_sql_q2(self, sub, company_id):
        return self._pan_with_branches(
            super()._display_activity_lines_sql_q2(sub, company_id), company_id
        )

    def _initial_balance_sql_q3(self, sub, company_id):
        return self._pan_with_branches(
            super()._initial_balance_sql_q3(sub, company_id), company_id
        )
