# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import Command, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import format_date

TYPES = ("asset_receivable", "liability_payable")


class AccountMoveMakeNetting(models.TransientModel):
    _inherit = "account.move.make.netting"

    pan_currency_id = fields.Many2one("res.currency", readonly=True)
    pan_amount = fields.Monetary(
        string="Netted Amount", currency_field="pan_currency_id", readonly=True
    )
    balance = fields.Monetary(currency_field="pan_currency_id")

    @api.model
    def default_get(self, fields_list):
        items = self.env["account.move.line"].browse(
            self.env.context.get("active_ids", [])
        )
        if (
            len(items.partner_id) != 1
            or len(items.account_id) < 2
            or any(
                not item.partner_id
                or item.parent_state != "posted"
                or item.reconciled
                or item.account_id.account_type not in TYPES
                for item in items
            )
        ):
            raise UserError(
                self.env._(
                    "Select posted items of one contact that are still open, on its "
                    "receivable and its payable account."
                )
            )
        if len(items.company_id) != 1:
            raise UserError(self.env._("Select items of one company."))
        if len(items.currency_id) != 1:
            raise UserError(self.env._("Select items in one currency."))
        # OCA takes the company the user works in
        self = self.with_company(items.company_id)
        res = super().default_get(fields_list)
        receive, pay = self._pan_open(items)
        currency = items.currency_id
        if currency.is_zero(min(receive, pay)):
            raise UserError(
                self.env._("There is nothing to net: all items are on one side.")
            )
        Journal = self.env["account.journal"]
        return {
            **res,
            "pan_currency_id": currency.id,
            "pan_amount": min(receive, pay),
            "balance": currency.round(abs(receive - pay)),
            "balance_type": "receive" if receive > pay else "pay",
            "journal_id": Journal.search(
                [
                    *Journal._check_company_domain(items.company_id),
                    ("type", "=", "general"),
                ],
                limit=1,
            ).id,
            "ref": self.env._("Netting"),
        }

    def _pan_open(self, items):
        """What is open to receive and to pay, per account as the entry has it"""
        open_amounts = [
            sum(some.mapped("amount_residual_currency"))
            for some in items.grouped("account_id").values()
        ]
        return (
            sum(amount for amount in open_amounts if amount > 0),
            -sum(amount for amount in open_amounts if amount < 0),
        )

    def _prepare_account_move(self):
        """OCA adds up what is open at the rates of the invoices and books that in the
        company's currency. Of two invoices of 400 dollars a part then stays open, or one
        is paid with more than the other. In dollars both are gone, and Odoo books the
        difference between the rates."""
        last = max(self.move_line_ids, key=lambda item: item.date)
        if self.date < last.date:
            raise UserError(
                self.env._(
                    "The date is before %(item)s of %(date)s, that is netted. Choose "
                    "that date or a later one.",
                    item=last.move_id.name,
                    date=format_date(self.env, last.date),
                )
            )
        vals = super()._prepare_account_move()
        items, company = self.move_line_ids, self.company_id
        currency = items.currency_id
        if currency == company.currency_id:
            return vals
        currency.ensure_one()
        receive, pay = self._pan_open(items)
        netted = currency.round(min(receive, pay))
        total = currency._convert(netted, company.currency_id, company, self.date)
        lines = []
        # A debit on what is to pay, a credit on what is to receive
        for sign in (1, -1):
            left, left_balance = netted, total
            for account, some in items.grouped("account_id").items():
                amount = -sign * sum(some.mapped("amount_residual_currency"))
                amount = currency.round(min(amount, left))
                if currency.compare_amounts(amount, 0) <= 0:
                    continue
                balance = company.currency_id.round(left_balance * amount / left)
                left = currency.round(left - amount)
                left_balance -= balance
                lines.append(
                    Command.create(
                        {
                            "account_id": account.id,
                            "partner_id": self.partner_id.id,
                            "currency_id": currency.id,
                            "amount_currency": sign * amount,
                            "balance": sign * balance,
                        }
                    )
                )
        return {**vals, "line_ids": lines}
