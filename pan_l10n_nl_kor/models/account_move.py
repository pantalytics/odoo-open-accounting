# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from datetime import timedelta

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools import format_date, formatLang

from .. import kor

SALES = ("out_invoice", "out_receipt", "out_refund")
BILLS = ("in_invoice", "in_receipt", "in_refund")


class AccountMove(models.Model):
    _inherit = "account.move"

    pan_kor_message = fields.Char(string="KOR", compute="_compute_pan_kor_message")

    pan_kor_wrong = fields.Boolean(
        string="Other KOR Taxes", compute="_compute_pan_kor_message"
    )

    def _pan_kor_day(self):
        self.ensure_one()
        today = fields.Date.context_today(self)
        if self.move_type in SALES:
            return self.invoice_date or today
        return self.invoice_date or self.date or today

    def _pan_kor_concerns(self):
        """A credit note has the taxes of its invoice, whatever the scheme says by then"""
        return self.filtered(
            lambda move: (
                move.state == "draft"
                and move.move_type in SALES + BILLS
                and not move.reversed_entry_id
                and move.company_id.sudo().root_id.pan_kor_start
            )
        )

    @api.depends(
        "state",
        "invoice_date",
        "date",
        "company_id",
        "invoice_line_ids.tax_ids",
        "invoice_line_ids.balance",
        "invoice_line_ids.account_id",
    )
    def _compute_pan_kor_message(self):
        concerns = self._pan_kor_concerns()
        (self - concerns).pan_kor_message = False
        (self - concerns).pan_kor_wrong = False
        for move in concerns:
            wrong = move._pan_kor_wrong_taxes()
            move.pan_kor_wrong = bool(wrong)
            move.pan_kor_message = wrong or move._pan_kor_over()

    def _pan_kor_wrong_taxes(self):
        self.ensure_one()
        day = self._pan_kor_day()
        taxes = self.invoice_line_ids.tax_ids._origin
        if self.company_id._pan_kor_on(day):
            if not any(tax._pan_kor_is_vat() for tax in taxes):
                if self.move_type in SALES and self._pan_kor_untaxed_lines():
                    return self.env._(
                        "Small businesses scheme (KOR): a line without a tax. An exempt "
                        "sale has an exempt tax."
                    )
                return False
            if self.move_type in SALES:
                return self.env._(
                    "Small businesses scheme (KOR): no VAT on an invoice of %s.",
                    format_date(self.env, day),
                )
            return self.env._(
                "Small businesses scheme (KOR): VAT is not deducted on a bill of %s.",
                format_date(self.env, day),
            )
        if taxes & self.company_id._pan_kor_position().tax_ids:
            return self.env._(
                "The small businesses scheme (KOR) does not apply on %s.",
                format_date(self.env, day),
            )
        return False

    def _pan_kor_untaxed_lines(self):
        """Turnover that nobody would count. What is no turnover is on another account:
        an amount passed on for somebody else on the balance sheet, an asset that was sold
        on Other Income. A credit note is as its invoice was."""
        if self.reversed_entry_id:
            return self.browse().invoice_line_ids
        return self.invoice_line_ids.filtered(
            lambda line: (
                line.display_type == "product"
                and not line.tax_ids
                and line.account_id.account_type == "income"
                and not line.company_currency_id.is_zero(line.balance)
            )
        )

    def _pan_kor_over(self, others=()):
        """[AF] "Ook de omzetoverschrijdende handeling zelf valt niet meer onder de
        btw-vrijstelling." ``others``: invoices posted together with this one."""
        self.ensure_one()
        company, day = self.company_id, self._pan_kor_day()
        if self.move_type not in SALES or not company._pan_kor_on(day):
            return False
        own = self._pan_kor_own()
        if own <= 0:
            return False
        first, last = company._pan_kor_year(day)
        turnover = own + company._pan_kor_turnover(first, last, self.ids)
        turnover += sum(amount for when, amount in others if first <= when <= last)
        if turnover <= kor.LIMIT:
            return False
        currency = company.currency_id
        return self.env._(
            "With this invoice the turnover of %(year)s is %(amount)s, above %(limit)s: "
            "the small businesses scheme (KOR) ends and this invoice has VAT. Fill in "
            "%(day)s as KOR Last Day in the Settings.",
            year=str(day.year),
            amount=formatLang(self.env, turnover, currency_obj=currency),
            limit=formatLang(self.env, kor.LIMIT, currency_obj=currency),
            day=format_date(self.env, day - timedelta(days=1)),
        )

    def _pan_kor_own(self):
        lines = self.invoice_line_ids.filtered(
            lambda line: (
                any(line.tax_ids.mapped("pan_kor_turnover"))
                and line.account_id.account_type not in ("asset_fixed", "income_other")
            )
        )
        return -sum(lines.mapped("balance"))

    def action_pan_kor_taxes(self):
        """The taxes of the day of the document. The prices stay."""
        for move in self._pan_kor_concerns():
            move._pan_kor_set_taxes()

    def _pan_kor_set_taxes(self):
        company, day = self.company_id, self._pan_kor_day()
        schemes = company._pan_kor_position().tax_ids
        applies = company._pan_kor_on(day)
        untaxed = self.browse().invoice_line_ids
        if applies and self.move_type in SALES:
            untaxed = self._pan_kor_untaxed_lines()
        for line in self.invoice_line_ids:
            # On a form that is not saved these are copies
            old = line.tax_ids._origin
            if line in untaxed:
                taxes = line._get_computed_taxes() or company._pan_kor_ref(kor.SALE)
            elif applies:
                taxes = company._pan_kor_map(old, day)
            elif old & schemes:
                taxes = line._get_computed_taxes() or old
                if taxes & schemes:
                    taxes = line._pan_kor_ordinary_taxes(schemes)
            else:
                continue
            if taxes != old:
                line.tax_ids = taxes

    @api.onchange("invoice_date", "date")
    def _onchange_pan_kor_day(self):
        for move in self._pan_kor_concerns():
            if move._pan_kor_wrong_taxes():
                move._pan_kor_set_taxes()

    def _post(self, soft=True):
        concerns, together = self._pan_kor_concerns(), []
        for move in concerns:
            # On a bill nothing changes for the vendor, only where the VAT is booked
            if move.move_type in BILLS and move._pan_kor_wrong_taxes():
                move._pan_kor_set_taxes()
            problem = move._pan_kor_wrong_taxes()
            if problem:
                raise UserError(
                    problem + " " + self.env._("Press Update KOR Taxes on the invoice.")
                )
            if problem := move._pan_kor_over(together):
                raise UserError(problem)
            if move.move_type in SALES and move.company_id._pan_kor_on(
                move._pan_kor_day()
            ):
                together.append((move._pan_kor_day(), move._pan_kor_own()))
        posted = super()._post(soft)
        days = {}
        for move in posted:
            day = move.invoice_date or move.date
            if move.company_id._pan_kor_on(day) and any(
                move.line_ids.tax_ids.mapped("pan_kor_turnover")
            ):
                days[move.company_id.root_id, day.year] = day
        for (company, _year), day in days.items():
            company._pan_kor_tell(day)
        return posted


class AccountMoveLine(models.Model):
    _inherit = "account.move.line"

    def _get_computed_taxes(self):
        taxes = super()._get_computed_taxes()
        move = self.move_id
        if not taxes or move.move_type not in SALES + BILLS:
            return taxes
        return self.company_id._pan_kor_map(taxes, move._pan_kor_day())

    def _pan_kor_ordinary_taxes(self, schemes):
        """For a line without a product: the tax that the scheme replaced, of the same
        rate, and on a sale the default of the company"""
        company = self.company_id.sudo().root_id
        taxes = self.env["account.tax"]
        for tax in self.tax_ids._origin:
            if tax not in schemes:
                taxes |= tax
            elif tax.type_tax_use == "sale":
                default = company.account_sale_tax_id
                taxes |= self.move_id.fiscal_position_id.map_tax(default)
            else:
                taxes |= tax.original_tax_ids.sorted(lambda t: (t.sequence, t.id))[:1]
        return taxes
