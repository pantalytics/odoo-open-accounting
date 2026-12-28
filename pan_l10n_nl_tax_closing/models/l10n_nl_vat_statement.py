# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from datetime import date

from dateutil.relativedelta import relativedelta

from odoo import Command, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import format_date, formatLang

from odoo.addons.pan_l10n_nl_books.models import filing


def btw_deadline(date_from, date_to):
    """The last day for the return and the payment.

    Belastingdienst, "Wanneer moeten mijn btw-aangifte en mijn betaling binnen zijn?"
    (read 27 December 2026): "uiterlijk op de laatste dag van de maand die volgt op het
    kwartaal of de maand waarover u aangifte doet", and per year "vóór 1 april".
    https://www.belastingdienst.nl/wps/wcm/connect/nl/btw/content/uiterste-aangifte-en-betaaldatums
    """
    if (date_to - date_from).days > 300:
        return date(date_to.year + 1, 3, 31)
    return date_to + relativedelta(months=1, day=31)


class VatStatement(models.Model):
    _inherit = "l10n.nl.vat.statement"

    pan_closing_ids = fields.One2many("pan.tax.closing", "pan_nl_statement_id")
    pan_closing_posted = fields.Boolean(compute="_compute_pan_closing")
    pan_closing_due = fields.Monetary(
        string="Amount Due",
        compute="_compute_pan_closing",
        help="Negative is to reclaim.",
    )

    @api.depends("pan_closing_ids.state", "pan_closing_ids.amount_due")
    def _compute_pan_closing(self):
        for statement in self:
            closing = statement.sudo().pan_closing_ids.filtered(
                lambda closing: closing.state == "posted"
            )
            statement.pan_closing_posted = bool(closing)
            statement.pan_closing_due = sum(closing.mapped("amount_due"))

    # The closing entry ---------------------------------------------------------------

    def _pan_vat_items(self):
        """The journal items that make the VAT column of this return"""
        self.ensure_one()
        if self.state == "draft":
            items = (
                self._get_all_statement_move_lines()
                | self._pan_tagged_by_hand()
                | self._pan_tagged_by_hand(earlier=True)
            )
        else:
            items = self.move_line_ids
        codes = filing.PAYABLE + filing.DEDUCTIBLE
        tags = [
            tag
            for tag, (code, column) in self._get_tags_map().items()
            if column == "btw" and self._strip_sign_in_tag_code(code) in codes
        ]
        return items.filtered(
            lambda item: (
                item.parent_state == "posted"
                and set(item.tax_tag_ids.ids) & set(tags)
                and item.account_id.internal_group in ("asset", "liability")
            )
        )

    def _pan_vat_per_box(self):
        """{box: VAT} as the Belastingdienst gets it: what OCA counted, and the corrections
        by hand that the return names under Before you file"""
        self.ensure_one()
        boxes = {line.code: line.btw for line in self.line_ids}
        tags = self._get_tags_map()
        for item in self._pan_vat_items():
            if item.tax_ids or item.tax_line_id:
                continue
            for tag in item.tax_tag_ids.filtered(lambda tag: tag.id in tags):
                code, column = tags[tag.id]
                if column == "btw":
                    code = self._strip_sign_in_tag_code(code)
                    sign = 1 if code in filing.DEDUCTIBLE else -1
                    boxes[code] = boxes.get(code, 0) + sign * item.balance
        return boxes

    def _pan_filed(self, whole=True):
        """In whole euros: positive to pay. OCA counts 5d in the total, 5e and 5f not."""
        boxes, total = self._pan_vat_per_box(), 0
        for codes, kind, sign in (
            (filing.PAYABLE, "payable", 1),
            (filing.DEDUCTIBLE, "deductible", -1),
            (("5d",), "neutral", 1),
        ):
            for code in codes:
                amount = boxes.get(code, 0)
                total += sign * (filing.whole_euros(amount, kind) if whole else amount)
        return total

    def _pan_closing_message(self):
        """An entry that says something else than the books or the return is worse than
        none"""
        self.ensure_one()
        by_hand = self.env["pan.tax.closing"].search(
            [
                ("company_id", "=", self.company_id.id),
                ("country_id", "=", self.env.ref("base.nl").id),
                ("state", "=", "posted"),
                ("pan_nl_statement_id", "=", False),
                ("date_from", "<=", self.to_date),
                ("date_to", ">=", self.from_date),
            ],
            limit=1,
        )
        if by_hand:
            return self.env._("There is a closing already: %s.", by_hand.display_name)
        booked = -sum(self._pan_vat_items().mapped("balance"))
        total = self._pan_filed(whole=False)
        if self.currency_id.is_zero(booked - total):
            return False
        return self.env._(
            "The VAT accounts say %(booked)s for the entries on this return, the return "
            "says %(total)s. As long as they differ there is no closing entry.",
            booked=formatLang(self.env, booked),
            total=formatLang(self.env, total),
        )

    def _pan_checks(self):
        messages = super()._pan_checks()
        if self.line_ids and not self.parent_id and not self._pan_changed():
            message = self._pan_closing_message()
            messages += [message] if message else []
        return messages

    def pan_create_closing(self):
        """Also for a return that was posted before this module came"""
        self.ensure_one()
        self = self._pan_for_all()  # noqa: PLW0642
        if self.state == "draft":
            raise UserError(self.env._("Post the return first."))
        if message := self._pan_closing_message():
            raise UserError(message)
        companies = self.env["res.company"].browse(self._get_company_ids_full_list())
        values = {
            "company_id": self.company_id.id,
            "company_ids": [Command.set(companies.ids)],
            "country_id": self.env.ref("base.nl").id,
            "date_from": self.from_date,
            "date_to": self.to_date,
            "date_due": btw_deadline(self.from_date, self.to_date),
            "is_rounded": True,
            "amount_filed": self._pan_filed(),
        }
        closing = self.pan_closing_ids
        if not closing:
            closing.check_access("create")
            closing = (
                closing.sudo()
                .create({**values, "pan_nl_statement_id": self.id})
                .sudo(False)
            )
        elif closing.state == "draft":
            closing.write(values)
        closing.action_post()

    def pan_view_closing(self):
        self.ensure_one()
        closing = self.pan_closing_ids
        if closing.move_count == 1:
            return closing.action_view_moves()
        return {
            "type": "ir.actions.act_window",
            "res_model": closing._name,
            "res_id": closing.id,
            "view_mode": "form",
        }

    def write(self, vals):
        """Reset takes the closing entry back too. A new state alone would leave it in the
        books, and the return could then be deleted."""
        if vals.get("state") == "draft" and any(
            statement.pan_closing_posted for statement in self
        ):
            raise UserError(self.env._("This changes with the buttons only."))
        return super().write(vals)

    def post(self):
        if not self.parent_id and self.to_date >= fields.Date.context_today(self):
            raise UserError(
                self.env._(
                    "This period can be closed after %s.",
                    format_date(self.env, self.to_date),
                )
            )
        res = super().post()
        every = self._pan_for_all()
        if self.line_ids and not self.parent_id and not every._pan_closing_message():
            self.pan_create_closing()
        return res

    def reset(self):
        self.pan_closing_ids.action_draft()
        return super().reset()
