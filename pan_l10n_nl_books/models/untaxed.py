# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""Sales and bills without any tax. OCA reads the items with a tax, so these are on no
return and nobody would know. Named, never counted or changed. An exempt sale has the tax
0% Exempt; a cost without VAT (wages, insurance, bank, depreciation) is not named."""

from odoo import api, fields, models
from odoo.fields import Domain
from odoo.tools import formatLang


class VatStatement(models.Model):
    _inherit = "l10n.nl.vat.statement"

    pan_untaxed_move_ids = fields.Many2many(
        "account.move",
        "pan_l10n_nl_vat_statement_untaxed_rel",
        "statement_id",
        "move_id",
        string="Entries without Tax",
        readonly=True,
        copy=False,
    )

    def post(self):
        """What this return named, the next one does not name again"""
        self.ensure_one()
        now, before = self._pan_untaxed(), self._pan_untaxed(earlier=True)
        found = [*now.values(), *before.values()]
        self.pan_untaxed_move_ids = self.env["account.move.line"].union(*found).move_id
        return super().post()

    def reset(self):
        res = super().reset()
        self.pan_untaxed_move_ids = False
        return res

    def _pan_check_untaxed(self):
        messages = []
        for earlier in (False, True):
            for kind, items in self._pan_untaxed(earlier).items():
                if not items:
                    continue
                sign = -1 if kind == "sale" else 1
                values = {
                    "moves": self._pan_names(items.move_id),
                    "amount": formatLang(self.env, sign * sum(items.mapped("balance"))),
                }
                messages.append(self._pan_untaxed_text(kind, earlier, values))
        return messages

    def _pan_untaxed_text(self, kind, earlier, values):
        _ = self.env._
        if kind == "sale" and earlier:
            return _(
                "Sales without tax from before this period, on no return: %(moves)s "
                "(%(amount)s).",
                **values,
            )
        if kind == "sale":
            return _(
                "Sales without tax, not on this return: %(moves)s (%(amount)s).",
                **values,
            )
        if earlier:
            return _(
                "Bills without tax from before this period: %(moves)s (%(amount)s).",
                **values,
            )
        return _("Bills without tax: %(moves)s (%(amount)s).", **values)

    def _pan_untaxed(self, earlier=False):
        """{"sale": items, "purchase": items} of this period, or from before it as far as
        no return that was posted named them"""
        self.ensure_one()
        Item = self.env["account.move.line"]
        if earlier:
            period = self._pan_before()
            if not period:
                return {"sale": Item, "purchase": Item}
            named = self.search(
                [
                    ("company_id", "=", self.company_id.id),
                    ("state", "in", ("posted", "final")),
                ]
            ).pan_untaxed_move_ids
            period &= Domain("move_id", "not in", named.ids)
        else:
            period = self._pan_days(
                Domain("date", ">=", self.from_date)
                & Domain("date", "<=", self.to_date)
            )
        companies = self.env["res.company"].browse(self._get_company_ids_full_list())
        untaxed = (
            period
            & Domain("company_id", "in", companies.ids)
            & Domain("parent_state", "=", "posted")
            & Domain("display_type", "=", "product")
            & Domain("tax_ids", "=", False)
            & Domain("tax_line_id", "=", False)
            & Domain("tax_tag_ids", "=", False)
            & Domain("balance", "!=", 0)
        )
        if self.multicompany_fiscal_unit:
            # Between the companies of a fiscal unit there is no VAT.
            own = companies.sudo().partner_id.ids
            untaxed &= Domain("move_id.commercial_partner_id", "not in", own)
        sales = Item.search(untaxed & self._pan_sales_domain(companies))
        bills = Item.search(untaxed & self._pan_bills_domain())
        return {
            "sale": sales,
            "purchase": bills.filtered(self._pan_expects_tax(bills)),
        }

    @api.model
    def _pan_sales_domain(self, companies):
        """Income on an invoice; turnover from the bank, the till or an entry that was
        paid or is to be paid. Not what is moved between periods, an opening balance or
        an exchange difference."""
        entry = Domain("move_id.move_type", "=", "entry")
        documents = Domain(
            "move_id.move_type", "in", self.env["account.move"].get_sale_types(True)
        )
        differences = (
            companies.income_currency_exchange_account_id
            | companies.expense_currency_exchange_account_id
            | companies.default_cash_difference_income_account_id
            | companies.default_cash_difference_expense_account_id
        )
        return (
            documents
            & Domain("account_id.account_type", "in", ("income", "income_other"))
        ) | (
            entry
            & Domain("account_id.account_type", "=", "income")
            & Domain("account_id", "not in", differences.ids)
            & Domain(
                "move_id.line_ids.account_type",
                "in",
                ("asset_receivable", "asset_cash"),
            )
            & ~Domain(
                "move_id.line_ids.account_type", "in", ("equity", "equity_unaffected")
            )
        )

    @api.model
    def _pan_bills_domain(self):
        return Domain("move_id.move_type", "in", ("in_invoice", "in_refund")) & Domain(
            "account_id.account_type", "in", ("expense", "expense_direct_cost")
        )

    @api.model
    def _pan_expects_tax(self, bills):
        """Many a cost has no VAT. One a bookkeeper looks at is on a bill without any tax,
        from abroad or from a vendor who does charge it on other bills."""
        with_tax = Domain("move_id.move_type", "in", ("in_invoice", "in_refund"))
        with_tax &= Domain("parent_state", "=", "posted") & Domain(
            "tax_ids", "!=", False
        )
        Item = self.env["account.move.line"]
        moves = Item.search(
            with_tax & Domain("move_id", "in", bills.move_id.ids)
        ).move_id
        vendors = bills.move_id.commercial_partner_id
        charging = Item.search(
            with_tax
            & Domain("company_id", "in", bills.company_id.ids)
            & Domain("move_id.commercial_partner_id", "in", vendors.ids)
        ).move_id.commercial_partner_id

        def expects(item):
            vendor = item.move_id.commercial_partner_id
            abroad = vendor.country_id and vendor.country_id.code != "NL"
            return item.move_id not in moves and (abroad or vendor in charging)

        return expects
