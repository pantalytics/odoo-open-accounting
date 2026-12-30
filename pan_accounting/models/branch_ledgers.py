# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""The ledgers of a branch.

A branch books on the accounts of its parent company. OCA's ledgers look for accounts of
the branch itself: the trial balance of a branch had no opening balances and left accounts
out, and its open items were empty. In these reports, "accounts of this company" means the
accounts it can book on."""

from odoo import api, models
from odoo.fields import Domain

FLAG = "pan_branch_accounts"


class AccountAccount(models.Model):
    _inherit = "account.account"

    @api.model
    def _search(self, domain, *args, **kwargs):
        if self.env.context.get(FLAG):
            domain = Domain(domain).map_conditions(self._pan_with_parents)
        return super()._search(domain, *args, **kwargs)

    def _pan_with_parents(self, condition):
        if condition.field_expr != "company_ids" or condition.operator != "in":
            return condition
        companies = self.env["res.company"].sudo().browse(condition.value)
        return Domain("company_ids", "in", companies.parent_ids.ids)


class FinancialReportWizard(models.AbstractModel):
    _inherit = "account_financial_report_abstract_wizard"

    def onchange(self, values, field_names, fields_spec):
        flagged = self.with_context(**{FLAG: True})
        return super(FinancialReportWizard, flagged).onchange(
            values, field_names, fields_spec
        )


class GeneralLedger(models.AbstractModel):
    _inherit = "report.account_financial_report.general_ledger"

    def _get_report_values(self, docids, data):
        flagged = self.with_context(**{FLAG: True})
        return super(GeneralLedger, flagged)._get_report_values(docids, data)


class TrialBalance(models.AbstractModel):
    _inherit = "report.account_financial_report.trial_balance"

    def _get_report_values(self, docids, data):
        flagged = self.with_context(**{FLAG: True})
        return super(TrialBalance, flagged)._get_report_values(docids, data)
