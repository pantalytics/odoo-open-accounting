# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""The same question without Odoo: exact fractions, no running totals, and it knows what a
credit note was for instead of finding it out. Written from the rules in the README."""

from dataclasses import dataclass, field
from fractions import Fraction as F


@dataclass
class Ordered:
    quantity: F  # in the unit of the order
    price: F  # of one of those, less discount, in the currency of the order
    received: F = F(0)
    needs_receipt: bool = True


@dataclass
class Asked:
    line: Ordered | None
    quantity: F  # in the unit of the order
    price: F  # of one of those, in the currency of the order, before rounding
    right_price: bool = True


@dataclass
class Bill:
    number: int
    day: str
    asks: list
    state: str = "draft"  # draft, posted, cancel
    paid: str = ""  # "", part, all
    by_hand: str = ""


@dataclass
class Credit:
    line: Ordered
    quantity: F = F(0)
    posted: bool = False


@dataclass
class World:
    lines: list
    percent: F = F(0)
    amount: F = F(0)
    order_to_company: F = F(1)
    bills: list = field(default_factory=list)
    credits: list = field(default_factory=list)

    def turn(self, bill):
        if bill.paid or bill.by_hand == "yes":
            group = "first"
        elif bill.by_hand:
            group = "last"
        else:
            group = {"posted": "middle", "draft": "middle late"}[bill.state]
        return (
            ["first", "middle", "middle late", "last"].index(group),
            bill.day,
            bill.number,
        )

    def asked(self, bill, line):
        return sum((a.quantity for a in bill.asks if a.line is line), F(0))

    def passes(self, ask):
        if ask.right_price:
            return True
        off = abs(ask.price - ask.line.price) * ask.quantity
        within = []
        if self.percent:
            limit = ask.line.price * ask.quantity * self.percent / 100
            within.append((off, limit))
        if self.amount:
            within.append((off * self.order_to_company, self.amount))
        for much, limit in within:
            # So close that a rounded cent decides: the scenario has to avoid it
            assert abs(much - limit) > F(5, 100), (much, limit)
        return bool(within) and all(much <= limit for much, limit in within)

    def answer(self, bill):
        if bill.state == "cancel":
            return False
        if bill.by_hand:
            return bill.by_hand
        if not any(a.line for a in bill.asks):
            return False
        if bill.paid == "all":
            return "no"
        earlier = [
            other
            for other in self.bills
            if other.state != "cancel" and self.turn(other) < self.turn(bill)
        ]
        wrong = any(a.line is None for a in bill.asks)
        waiting, nothing = 0, 0
        for line in self.lines:
            mine = self.asked(bill, line)
            if not mine:
                continue
            taken = sum((self.asked(other, line) for other in earlier), F(0))
            taken -= sum(
                (c.quantity for c in self.credits if c.line is line and c.posted), F(0)
            )
            if taken + mine > line.quantity:
                wrong = True
            if line.needs_receipt:
                waiting += 1
                left = line.received - taken
                if left <= 0:
                    nothing += 1
                if left < mine:
                    wrong = True
        if waiting and waiting == nothing:
            return "no"
        if not all(self.passes(a) for a in bill.asks if a.line):
            wrong = True
        return "exception" if wrong else "yes"
