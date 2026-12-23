# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""What is left to pay of an invoice, with the payments that are registered.

A payment without an entry of its own leaves the invoice in "In Payment" with all of it
open, until the bank line is matched. Community keeps it there when less arrives than was
registered, and when a match is undone. So count what is still on its way. Where the
books do not tell which payment a bank line is, nobody is reminded: the run counts it."""

from odoo import fields, models


class ResCompany(models.Model):
    _inherit = "res.company"

    def _pan_tolerance(self, item):
        """The amount below which nobody is reminded, in the currency of the item."""
        return self.currency_id._convert(
            self.credit_control_tolerance,
            item.currency_id,
            self,
            fields.Date.context_today(self),
        )


class AccountMoveLine(models.Model):
    _inherit = "account.move.line"

    def _pan_left_to_pay(self):
        """{item: open amount in its currency, less the payments on their way}"""
        left = {
            item: item.amount_residual_currency
            if item.currency_id != item.company_currency_id
            else item.amount_residual
            for item in self
        }
        covered = self.move_id.sudo()._pan_on_its_way()
        return {
            item: item.currency_id.round(amount - covered.get(item.id, 0.0))
            for item, amount in left.items()
        }


class AccountMove(models.Model):
    _inherit = "account.move"

    def _pan_on_its_way(self):
        """{id of a journal item: what registered payments still bring in}

        The oldest item first, over all the invoices of a payment. A credit note that was
        paid along brings in its own amount, also when the bank line is matched with the
        invoice only."""
        invoices, payments = self, self.env["account.payment"]
        while True:
            payments = invoices.matched_payment_ids.filtered(
                lambda p: p.state in ("in_process", "paid") and not p.move_id
            )
            more = payments.invoice_ids - invoices
            if not more:
                break
            invoices |= more
        if not payments:
            return {}
        arrived = invoices._pan_arrived(payments)
        items = (
            invoices._pan_items()
            .filtered(lambda x: not x.reconciled and x.parent_state == "posted")
            .sorted(lambda x: (x.date_maturity or x.date, x.id))
        )
        need = {item: item.amount_residual_currency for item in items}
        for payment in payments.sorted(lambda p: (p.date, p.id)):
            sign = 1 if payment.payment_type == "inbound" else -1
            mine = items.filtered(lambda x, p=payment: x.move_id in p.invoice_ids)
            credits = mine.filtered(lambda x, sign=sign: need[x] * sign < 0)
            along = sum(
                x.currency_id._convert(
                    abs(need[x]), payment.currency_id, x.company_id, payment.date
                )
                for x in credits
            )
            total = along + (0.0 if payment in arrived else payment.amount)
            part = 1.0  # what is left of this total
            for item in mine - credits:
                whole = payment.currency_id._convert(
                    total, item.currency_id, item.company_id, payment.date
                )
                if not whole or part <= 0:
                    break
                take = min(whole * part, abs(need[item]))
                part -= take / whole
                need[item] -= sign * take
                if (
                    payment not in arrived
                    and item.discount_date
                    and payment.date <= item.discount_date
                    and item.currency_id.compare_amounts(
                        take, abs(item.discount_amount_currency)
                    )
                    >= 0
                ):
                    need[item] = 0.0
            if along:
                used = min(total * (1 - part) / along, 1.0)
                for item in credits:
                    need[item] *= 1 - used
        return {item.id: item.amount_residual_currency - need[item] for item in items}

    def _pan_items(self):
        return self.line_ids.filtered(
            lambda item: (
                item.account_id.account_type
                in ("asset_receivable", "liability_payable")
            )
        )

    def _pan_received(self):
        """What is matched with these invoices: per bank line, or entry made by hand"""
        received = {}
        for item in self._pan_items():
            for partial in item.matched_credit_ids | item.matched_debit_ids:
                other = (partial.debit_move_id | partial.credit_move_id) - item
                move = other.move_id
                if move.move_type != "entry" or move.origin_payment_id:
                    continue
                line = received.setdefault(
                    move,
                    {
                        "bank": bool(move.statement_line_id),
                        "invoices": self.browse(),
                        "day": partial.create_date,
                        "company": 0.0,
                        "own": 0.0,
                        "currency": item.currency_id,
                        "left": 1.0,  # what no payment stands for yet
                    },
                )
                line["invoices"] |= item.move_id
                line["day"] = min(line["day"], partial.create_date)
                line["company"] += partial.amount
                line["own"] += (
                    partial.debit_amount_currency
                    if item == partial.debit_move_id
                    else partial.credit_amount_currency
                )
                if line["currency"] != item.currency_id:
                    line["currency"] = False
        return list(received.values())

    def _pan_arrived(self, payments):
        """The payments that the bank has reported, in full or for less.

        Community marks a payment of the amount of the bank line as paid, so those come
        first. A line of another amount stands for what is left of a payment that came in
        for less, else for the smallest payments that fit in it, and for one at least."""
        lines = self._pan_received()
        payments = payments.sorted(
            lambda p: (p.state != "paid", p.amount, p.date, p.id)
        )
        rest = dict.fromkeys(payments, 1.0)  # what did not come in yet

        def size(line, payment):
            """What is left of the line and of the payment, in one currency"""
            if line["currency"] == payment.currency_id:
                has, wants = line["own"], payment.amount
            else:
                has = line["company"]
                wants = abs(payment.amount_company_currency_signed)
            return has * line["left"], wants * rest[payment]

        def fits(line, payment):
            return (
                line["left"] > 0
                and rest[payment] > 0
                and (line["bank"] or payment.state == "paid")
                and payment.invoice_ids & line["invoices"]
                and payment.create_date <= line["day"]
            )

        def difference(line, payment):
            return payment.currency_id.compare_amounts(*size(line, payment))

        def stands_for(line, payment):
            has, wants = size(line, payment)
            more = difference(line, payment)
            line["left"] *= 1 - wants / has if more > 0 else 0.0
            rest[payment] *= 1 - has / wants if more < 0 else 0.0

        for payment in payments:
            for line in lines:
                if fits(line, payment) and not difference(line, payment):
                    stands_for(line, payment)
        lines = [line for line in lines if line["bank"]]
        # one payment for several invoices, that came in more than one line
        for payment in payments.filtered(lambda p: p.state == "paid"):
            for line in lines:
                if fits(line, payment):
                    stands_for(line, payment)
        # the lines that can be of one payment only tell most, so they go first
        lines.sort(key=lambda line: len(payments.filtered(lambda p: fits(line, p))))
        for line in lines:
            for payment in payments:
                if rest[payment] < 1 and fits(line, payment):
                    stands_for(line, payment)
            first = line["left"] == 1
            for payment in payments:
                if fits(line, payment) and (first or difference(line, payment) >= 0):
                    stands_for(line, payment)
                    first = False
        return payments.filtered(lambda p: rest[p] < 1)
