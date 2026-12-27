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

    # --- The return of a country ------------------------------------------------------

    def _pan_country_returns(self):
        """{fiscal country: (model of its return, its menu)}, for a return that closes the
        period itself. It counts for a company when its app is installed."""
        return {"BE": ("pan.l10n.be.vat.return", "pan_l10n_be_books.menu_vat_return")}

    def _pan_country_return(self):
        """(model, menu) of the return that closes the periods of this company, or False.
        A branch has the country and the taxes of its company."""
        self.ensure_one()
        root = self.sudo().root_id
        country = root.account_fiscal_country_id
        model, menu = self._pan_country_returns().get(country.code, (None, None))
        if model not in self.env:
            return False
        # A company with another chart has no tax grids of the country: that return would
        # be empty
        grids = (
            self.env["account.tax.repartition.line"]
            .sudo()
            .search_count(
                [
                    ("company_id", "child_of", root.id),
                    ("tag_ids.country_id", "=", country.id),
                ],
                limit=1,
            )
        )
        return (model, menu) if grids else False

    def _pan_country_return_name(self):
        """As the user finds it"""
        model, menu = self._pan_country_return()
        menu = self.env.ref(menu, raise_if_not_found=False)
        if menu:
            return menu.sudo().complete_name.replace("/", " > ")
        return self.env["ir.model"]._get(model).name

    def _pan_closing_countries(self):
        """For which countries this company closes with a tax closing: its own when there
        is no return for it, and those where it has a foreign VAT number"""
        self.ensure_one()
        own = self.sudo().root_id.account_fiscal_country_id
        Position = self.env["account.fiscal.position"].sudo()
        foreign = Position.search(
            [*Position._check_company_domain(self), ("foreign_vat", "!=", False)]
        ).country_id
        if self._pan_country_return():
            return foreign - own
        return own | foreign

    def _pan_uses_tax_closing(self):
        """Whether the settings of the closing entry do something for this company"""
        return not self._pan_country_return() or bool(self._pan_closing_countries())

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
