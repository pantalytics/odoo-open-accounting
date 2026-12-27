# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import fields, models

SETTINGS = {
    "pan_tax_office_id": (
        "res.partner",
        "Tax Office",
        "[]",
    ),
    "pan_tax_closing_journal_id": (
        "account.journal",
        "Tax Closing Journal",
        "[('type', '=', 'general')]",
    ),
    "pan_tax_rounding_account_id": (
        "account.account",
        "Tax Rounding Account",
        "[('internal_group', 'in', ('income', 'expense'))]",
    ),
    "pan_tax_group_account_id": (
        "account.account",
        "Account between VAT Group Members",
        "[('internal_group', 'in', ('asset', 'liability'))]",
    ),
}


def setting(name, **options):
    model, label, domain = SETTINGS[name]
    return fields.Many2one(
        model, string=label, domain=domain, check_company=True, **options
    )


class ResCompany(models.Model):
    _inherit = "res.company"

    pan_tax_office_id = setting("pan_tax_office_id")
    pan_tax_closing_journal_id = setting("pan_tax_closing_journal_id")
    pan_tax_rounding_account_id = setting("pan_tax_rounding_account_id")
    pan_tax_group_account_id = setting("pan_tax_group_account_id")

    def _pan_tax_setting(self, name):
        """Of the company, else of the nearest one above it"""
        self.ensure_one()
        for company in self.sudo().parent_ids[::-1]:
            if company[name]:
                return company[name].sudo(False)
        return self.env[self._fields[name].comodel_name]

    def _pan_tax_rounding_account(self, balance):
        """Where the difference with the filed amount goes. ``balance`` is what is booked
        on it: positive is a loss. For a country that has accounts of its own."""
        self.ensure_one()
        return self._pan_tax_setting("pan_tax_rounding_account_id")

    def _pan_tax_companies(self):
        """What is on the return of this company: itself, and its branches as far as they
        do not have a VAT number of their own"""
        self.ensure_one()
        found = self
        for branch in self.sudo().child_ids.sudo(False):
            if not branch.sudo().vat or branch.sudo().vat == self.sudo().vat:
                found |= branch._pan_tax_companies()
        return found
