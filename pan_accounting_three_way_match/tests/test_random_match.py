# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""Random orders, receipts, returns, bills, credit notes and payments. After every step all
the bills of the order say what the plain model says."""

import random
from collections import Counter
from fractions import Fraction as F

from odoo.tests import tagged

from .common import MatchCommon
from .plain_model import Asked, Bill, Credit, Ordered, World

RATE = F(8, 10)  # euro for a dollar, in the first half of 2026


@tagged("post_install", "-at_install")
class TestRandomMatch(MatchCommon):
    def test_random(self):
        seen = Counter()
        for seed in range(40):
            self.rng = random.Random(seed)
            self.log = [f"seed {seed}"]
            with self.subTest(seed=seed):
                self.start()
                for _step in range(14):
                    self.rng.choice(self.STEPS)(self)
                    seen.update(self.compare())
        # Every answer came by often enough to mean something
        for answer in ("yes", "no", "exception"):
            self.assertGreater(seen[answer], 200, seen)

    def start(self):
        rng = self.rng
        self.currency = rng.choice([self.company.currency_id, self.eur])
        self.percent, self.amount = rng.choice([(0, 0), (3, 0), (0, 7), (3, 7)])
        self.company.write(
            {
                "pan_match_tolerance_percent": self.percent,
                "pan_match_tolerance_amount": self.amount,
            }
        )
        specs, ordered = [], []
        for _number in range(rng.randint(1, 3)):
            product = rng.choice([self.hours, self.hours, self.freight])
            uom, size = rng.choice([(self.unit, 1), (self.unit, 1), (self.dozen, 12)])
            quantity = rng.randint(2, 12)
            price = rng.randint(200, 9000)  # cents
            discount = rng.choice([0, 0, 0, 25])
            specs.append(
                (
                    product,
                    quantity,
                    price / 100,
                    {"product_uom_id": uom.id, "discount": discount},
                )
            )
            line = Ordered(
                F(quantity),
                F(price, 100) * (100 - discount) / 100,
                needs_receipt=product == self.hours,
            )
            line.size = size
            ordered.append(line)
        self.lines = self.order(*specs, currency=self.currency).order_line
        self.world = World(
            ordered,
            F(self.percent),
            F(self.amount),
            1 if self.currency == self.company.currency_id else 1 / RATE,
        )
        self.moves = {}
        self.log.append(repr(ordered))

    # Steps ---------------------------------------------------------------------

    def step_receive(self):
        at = self.rng.randrange(len(self.lines))
        plain, line = self.world.lines[at], self.lines[at]
        if not plain.needs_receipt:
            return
        plain.received = F(self.rng.randint(0, int(plain.quantity) + 1))
        line.qty_received = float(plain.received)
        self.log.append(f"received {at}: {plain.received}")

    def step_all_in(self):
        for plain, line in zip(self.world.lines, self.lines, strict=True):
            if plain.needs_receipt:
                plain.received = plain.quantity
                line.qty_received = float(plain.quantity)
        self.log.append("all in")

    def step_bill(self):
        rng = self.rng
        currency = rng.choice([self.currency, self.company.currency_id, self.eur])
        # What one of the order's currency is on the bill
        rate = F(1)
        if currency != self.currency:
            rate = RATE if currency == self.eur else 1 / RATE
        asks, specs = [], []
        for plain, line in zip(self.world.lines, self.lines, strict=True):
            if rng.random() < 0.25:
                continue
            quantity = F(rng.randint(1, int(plain.quantity) + rng.choice([0, 0, 1])))
            wrong = rng.choice([None] * 5 + [F(101, 100), F(110, 100), F(90, 100)])
            price = plain.price * (wrong or 1)
            size, uom = 1, line.product_uom_id
            if plain.size == 12 and rng.random() < 0.4:
                size, uom = 12, self.unit
            # Four decimals of the vendor, two when it is in another currency
            typed = price * rate / size
            if size == 1 and currency != self.currency:
                typed = F(round(typed * 100), 100)
            asks.append(Asked(plain, quantity, price, wrong is None))
            specs.append(
                (line, float(quantity * size), float(typed), {"product_uom_id": uom.id})
            )
        if asks and rng.random() < 0.1:
            asks.append(Asked(None, F(1), F(3)))
            specs.append(("Surcharge", 1, 3))
        if rng.random() < 0.1:
            specs.append((self.lines[0], 1, 0))  # a free one, that nobody counts
        if not asks:
            return
        day = f"2026-06-{rng.randint(1, 28):02}"
        move = self.bill(*specs, day=day, currency=currency, post=rng.random() < 0.8)
        plain = Bill(
            move.id, day, asks, "posted" if move.state == "posted" else "draft"
        )
        self.world.bills.append(plain)
        self.moves[move.id] = move
        self.log.append(f"bill {plain}")

    def pick(self, *states, paid=False):
        found = [
            bill
            for bill in self.world.bills
            if bill.state in states and bool(bill.paid) == paid
        ]
        return self.rng.choice(found) if found else None

    def step_pay(self):
        if not (bill := self.pick("posted")):
            return
        move = self.moves[bill.number]
        part = self.rng.random() < 0.3
        vals = {"amount": move.amount_residual / 2} if part else {}
        self.pay(move, **vals)
        bill.paid = "part" if part else "all"
        self.log.append(f"paid {bill.paid}: {bill.number}")

    def step_state(self):
        if not (bill := self.pick("draft", "posted")):
            return
        move = self.moves[bill.number]
        if any(credit.of is bill for credit in self.world.credits):
            return
        if bill.state == "draft":
            if self.rng.random() < 0.5:
                move.action_post()
                bill.state = "posted"
            else:
                move.button_cancel()
                bill.state = "cancel"
        else:
            move.button_draft()
            bill.state = "draft"
        self.log.append(f"{bill.state}: {bill.number}")

    def step_by_hand(self):
        if not self.world.bills:
            return
        bill = self.rng.choice(self.world.bills)
        if bill.state == "cancel":
            return
        bill.by_hand = self.rng.choice(["", "", "yes", "no", "exception"])
        self.moves[bill.number].pan_should_be_paid_manual = bill.by_hand or False
        self.log.append(f"by hand {bill.by_hand}: {bill.number}")

    def step_credit_note(self):
        if not (bill := self.pick("posted")):
            return
        if any(credit.of is bill for credit in self.world.credits):
            return
        at = self.rng.randrange(len(bill.asks))
        ask = bill.asks[at]
        if ask.line is None:
            return
        move = self.moves[bill.number]
        note = move._reverse_moves([{"invoice_date": "2026-06-29"}])
        line = self.lines[self.world.lines.index(ask.line)]
        items = note.invoice_line_ids
        item = items.filtered(lambda ln: ln.purchase_line_id == line and ln.price_unit)
        (items - item).unlink()
        credit = Credit(ask.line)
        credit.of = bill
        if ask.right_price or self.rng.random() < 0.5:
            part = self.rng.randint(1, int(ask.quantity))
            item.quantity = item.quantity / float(ask.quantity) * part
            credit.quantity = F(part)
        elif ask.price > ask.line.price:
            # The vendor gives back what was too much, and nothing went back
            too_much = 1 - ask.line.price / ask.price
            item.price_unit = item.price_unit * float(too_much)
            ask.right_price = True
        else:
            note.unlink()
            return
        note.action_post()
        credit.posted = True
        self.world.credits.append(credit)
        # Community matches it with the bill at once
        bill.paid = {"not_paid": "", "partial": "part"}.get(move.payment_state, "all")
        self.log.append(f"credit {credit}: {bill.number}")

    def step_order(self):
        at = self.rng.randrange(len(self.lines))
        plain, line = self.world.lines[at], self.lines[at]
        plain.quantity = F(max(1, int(plain.quantity) + self.rng.choice([-1, 1, 2])))
        price, discount = line.price_unit, line.discount
        line.product_qty = float(plain.quantity)
        # Community looks up the price again for another quantity
        line.write({"price_unit": price, "discount": discount})
        self.log.append(f"ordered {at}: {plain.quantity}")

    STEPS = (
        [step_receive] * 3
        + [step_all_in] * 4
        + [step_bill] * 5
        + [step_pay, step_pay, step_state, step_by_hand, step_credit_note, step_order]
    )

    def compare(self):
        self.env.flush_all()
        answers = []
        released = Counter()
        for bill in self.world.bills:
            answer = self.world.answer(bill)
            move = self.moves[bill.number]
            self.assertEqual(
                move.pan_should_be_paid or False,
                answer,
                "\n".join([*self.log, str(bill), move.pan_should_be_paid_reason or ""]),
            )
            # The stored answer is the one of now
            self.assertEqual(move._pan_match()[move][0], answer)
            answers.append(answer)
            if answer == "yes" and not bill.by_hand and not bill.paid:
                for ask in bill.asks:
                    released[id(ask.line)] += ask.quantity
        # What waits for payment never asks for more than came in
        for line in self.world.lines:
            if line.needs_receipt:
                taken = sum(
                    c.quantity
                    for c in self.world.credits
                    if c.line is line and c.posted
                )
                self.assertLessEqual(released[id(line)], line.received + taken)
        return answers
