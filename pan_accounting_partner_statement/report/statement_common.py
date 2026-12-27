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

    def _get_account_display_lines(
        self, company_id, partner_ids, date_start, date_end, account_type
    ):
        """The word OCA writes at a payment, in the language of the contact"""
        lines = super()._get_account_display_lines(
            company_id, partner_ids, date_start, date_end, account_type
        )
        word = code_translations.get_python_translations(
            "partner_statement", self.env.lang or "en_US"
        ).get("Payment", "Payment")
        for partner in self.env["res.partner"].browse(partner_ids):
            for line in lines[partner.id]:
                if line["name"] == "/" and line["ref"] == word:
                    line["ref"] = self._pan_in_language(partner).env._("Payment")
        return lines

    def _display_outstanding_lines_sql_q3(self, sub, company_id):
        return self._pan_with_branches(
            super()._display_outstanding_lines_sql_q3(sub, company_id), company_id
        )

    def _display_activity_lines_sql_q2(self, sub, company_id):
        return self._pan_with_branches(
            super()._display_activity_lines_sql_q2(sub, company_id), company_id
        )

    def _initial_balance_sql_q3(self, sub, company_id):
        return self._pan_with_branches(
            super()._initial_balance_sql_q3(sub, company_id), company_id
        )
