# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, models
from odoo.exceptions import AccessError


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
        return super()._get_report_values(docids, data)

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
