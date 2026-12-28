# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""Should Be Paid: what a bill asks, against the order and what came in.

What came in is shared out over the bills of an order: first to the bills that are paid or
released by hand, then to the posted ones by date, then to the drafts. So bills that say Yes
never ask together for more than came in. All prices are compared in the currency of the
order, and without tax."""

from collections import defaultdict

from odoo import api, fields, models
from odoo.exceptions import AccessError
from odoo.tools.misc import formatLang

from odoo.addons.pan_accounting.models.flow_fields import defaults_given

ANSWERS = [("yes", "Yes"), ("no", "No"), ("exception", "Exception")]
NOTHING_LEFT = ("paid", "in_payment", "reversed")
BY_HAND = "pan_should_be_paid_manual"
SIGNED_BY = ("pan_should_be_paid_user_id", "pan_should_be_paid_date")
DEPENDS = (
    "move_type",
    "state",
    "payment_state",
    "invoice_date",
    "currency_id",
    "invoice_currency_rate",
    "company_id",
    BY_HAND,
    "invoice_line_ids.display_type",
    "invoice_line_ids.product_id",
    "invoice_line_ids.product_uom_id",
    "invoice_line_ids.quantity",
    "invoice_line_ids.price_subtotal",
    "invoice_line_ids.purchase_line_id",
    "invoice_line_ids.purchase_line_id.order_id.state",
    "invoice_line_ids.purchase_line_id.order_id.currency_id",
    "invoice_line_ids.purchase_line_id.order_id.order_line.qty_received",
    "invoice_line_ids.purchase_line_id.order_id.order_line.product_qty",
    "invoice_line_ids.purchase_line_id.order_id.order_line.product_uom_id",
    "invoice_line_ids.purchase_line_id.order_id.order_line.price_unit",
    "invoice_line_ids.purchase_line_id.order_id.order_line.discount",
    "invoice_line_ids.purchase_line_id.order_id.order_line.tax_ids",
    "invoice_line_ids.purchase_line_id.product_id.purchase_method",
    # The other bills and credit notes of the order
    "invoice_line_ids.purchase_line_id.order_id.order_line.invoice_lines.quantity",
    "invoice_line_ids.purchase_line_id.order_id.order_line.invoice_lines.price_subtotal",
    "invoice_line_ids.purchase_line_id.order_id.order_line.invoice_lines.move_id.state",
    "invoice_line_ids.purchase_line_id.order_id.order_line.invoice_lines.move_id.payment_state",
    "invoice_line_ids.purchase_line_id.order_id.order_line.invoice_lines.move_id.invoice_date",
    "invoice_line_ids.purchase_line_id.order_id.order_line.invoice_lines.move_id."
    + BY_HAND,
)


class AccountMove(models.Model):
    _inherit = "account.move"

    pan_three_way_match = fields.Boolean(related="company_id.pan_three_way_match")
    pan_should_be_paid = fields.Selection(
        ANSWERS,
        string="Should Be Paid",
        compute="_compute_pan_should_be_paid",
        store=True,
        copy=False,
    )
    pan_should_be_paid_manual = fields.Selection(
        ANSWERS, string="Should Be Paid, by Hand", copy=False, tracking=True
    )
    pan_should_be_paid_user_id = fields.Many2one(
        "res.users", string="Set by", readonly=True, copy=False
    )
    pan_should_be_paid_date = fields.Datetime("Set on", readonly=True, copy=False)
    pan_should_be_paid_reason = fields.Text(
        "Reason", compute="_compute_pan_should_be_paid_reason", compute_sudo=True
    )

    @api.depends(*DEPENDS)
    def _compute_pan_should_be_paid(self):
        for move, (answer, _problems) in self._pan_match().items():
            move.pan_should_be_paid = answer

    # By hand -------------------------------------------------------------------

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            by_default = defaults_given(self).get(BY_HAND)
            for vals in vals_list:
                vals.update(dict.fromkeys(SIGNED_BY, False))
                if vals.get(BY_HAND, by_default):
                    self._pan_check_by_hand()
                    vals.update(self._pan_signature())
        return super().create(vals_list)

    def write(self, vals):
        if self.env.su:
            return super().write(vals)
        vals = {name: value for name, value in vals.items() if name not in SIGNED_BY}
        if BY_HAND not in vals:
            return super().write(vals)
        changed = self.filtered(lambda move: move[BY_HAND] != (vals[BY_HAND] or False))
        if changed:
            self._pan_check_by_hand()
        result = super().write(vals)
        if changed:
            super(AccountMove, changed).write(
                self._pan_signature()
                if vals[BY_HAND]
                else dict.fromkeys(SIGNED_BY, False)
            )
        return result

    def _pan_check_by_hand(self):
        """Who orders does not release the payment too."""
        if not self.env.user.has_group("account.group_account_invoice"):
            raise AccessError(
                self.env._("You need the access right Invoicing to set Should Be Paid.")
            )

    def _pan_signature(self):
        return dict(zip(SIGNED_BY, (self.env.uid, fields.Datetime.now()), strict=True))

    # Matching ------------------------------------------------------------------

    def _pan_held(self):
        """{bill: "no" or "exception"}, for the bills that are not to be paid"""
        answers = self.sudo()._pan_match()
        return {
            move: answers[move.sudo()][0]
            for move in self
            if answers[move.sudo()][0] in ("no", "exception")
        }

    def _pan_match(self):
        """{entry: (answer, problems)}. Without an order there is nothing to match, so no
        answer, unless somebody gave one."""
        result = {move: (False, []) for move in self}
        bills = self.filtered(
            lambda move: (
                move.move_type == "in_invoice"
                and move.state != "cancel"
                and move.payment_state != "invoicing_legacy"
                and move.company_id.pan_three_way_match
            )
        )
        found = bills._pan_problems()
        for bill in bills:
            answer = False
            if bill in found:
                problems, goods_lines, nothing_in = found[bill]
                if bill.state == "posted" and bill.payment_state in NOTHING_LEFT:
                    answer = "no"
                elif goods_lines and goods_lines == nothing_in:
                    answer = "no"
                else:
                    answer = "exception" if problems else "yes"
            result[bill] = (bill[BY_HAND] or answer, found.get(bill, ([],))[0])
        return result

    def _pan_match_lines(self):
        """The lines that ask for money. For a free sample nothing is paid."""
        return self.invoice_line_ids.filtered(
            lambda ln: (
                ln.display_type == "product"
                and not ln.currency_id.is_zero(ln.price_subtotal)
            )
        )

    def _pan_match_order(self):
        """The order in which the bills get what came in"""
        self.ensure_one()
        if self.payment_state in (*NOTHING_LEFT, "partial") or self[BY_HAND] == "yes":
            turn = 0
        elif self[BY_HAND]:
            turn = 3
        else:
            turn = 1 if self.state == "posted" else 2
        day = self.invoice_date or fields.Date.context_today(self)
        return turn, day, self._origin.id or float("inf")

    def _pan_problems(self):
        """{bill: (problems, lines that wait for a receipt, those with nothing in)}, for
        the bills with an order"""
        orders = {}
        # All at once in memory, instead of a query for each bill
        self.invoice_line_ids.purchase_line_id.mapped("order_id")
        for bill in self:
            lines = bill.invoice_line_ids.filtered(
                lambda ln: ln.display_type == "product"
            )
            if ordered := lines.purchase_line_id.order_id._origin:
                orders[bill] = ordered
        if not orders:
            return {}
        all_orders = self.env["purchase.order"].union(*orders.values())
        moves_of = defaultdict(self.browse)
        others = (
            self.env["account.move.line"]
            .search(
                [
                    ("purchase_line_id.order_id", "in", all_orders.ids),
                    ("parent_state", "!=", "cancel"),
                    ("move_id.move_type", "in", ("in_invoice", "in_refund")),
                ]
            )
            .filtered(lambda ln: ln.move_id not in self._origin)
        )
        for line in others:
            moves_of[line.purchase_line_id.order_id] |= line.move_id
        found = {}
        for bill, ordered in orders.items():
            for order in ordered:
                moves_of[order] |= bill
            loose = bill._pan_match_lines().filtered(lambda ln: not ln.purchase_line_id)
            found[bill] = [
                [{"kinds": ["loose"], "name": line.name} for line in loose],
                0,
                0,
            ]
        for order in all_orders:
            moves_of[order]._pan_match_with(order, found)
        return {bill: tuple(answer) for bill, answer in found.items()}

    def _pan_match_with(self, order, found):
        """Go over all the bills of one order, and add to `found` what is wrong with them"""
        prices = {
            line: line._pan_unit_price()
            for line in order.order_line
            if not line.display_type
        }
        shares = {move: move._pan_share(order, prices) for move in self}
        billed, corrections = self._pan_credit_notes(shares, prices)
        advance = sum(
            -share["amount"]
            for move in self
            if move.move_type == "in_refund" and move.state == "posted"
            for line, share in shares[move].items()
            if line.is_downpayment
        )
        worth = sum(
            line.product_qty * price
            for line, price in prices.items()
            if not line.is_downpayment
        )
        bills = self.filtered(lambda move: move.move_type == "in_invoice")
        for bill in bills.sorted(lambda move: move._pan_match_order()):
            asks = False
            for line, share in shares[bill].items():
                before = billed[line]
                billed[line] += share["quantity"]
                asks |= share["quantity"] > 0
                if line.is_downpayment:
                    advance += share["amount"]
                if bill not in found:
                    continue
                corrected = corrections[bill, line]
                problem = bill._pan_check(line, share, before, corrected, prices[line])
                if share["quantity"] > 0 and line._pan_waits_for_receipt():
                    found[bill][1] += 1
                    found[bill][2] += "none" in problem["kinds"]
                if problem["kinds"]:
                    found[bill][0].append(problem)
            if bill not in found or not asks or order.currency_id.is_zero(advance):
                continue
            # What was paid in advance comes off before the order is billed in full
            asked = advance + sum(
                billed[line] * price
                for line, price in prices.items()
                if not line.is_downpayment
            )
            if advance > 0 and order.currency_id.compare_amounts(asked, worth) > 0:
                found[bill][0].append(
                    {
                        "kinds": ["advance"],
                        "name": order.name,
                        "too_much": asked - worth,
                        "currency": order.currency_id,
                    }
                )

    def _pan_rate(self, order, line):
        """What one of the bill's currency is in that of the order, on the day of the bill,
        with the rate on the bill. A down payment went on the order at that day's rate."""
        self.ensure_one()
        currency, company = self.currency_id, self.company_id
        if currency == order.currency_id:
            return 1.0
        Currency = self.env["res.currency"]
        if line.is_downpayment:
            day = order.date_order or fields.Date.context_today(self)
            return Currency._get_conversion_rate(
                currency, order.currency_id, order.company_id, day
            )
        return Currency._get_conversion_rate(
            company.currency_id,
            order.currency_id,
            company,
            self.invoice_date or fields.Date.context_today(self),
        ) / (self.invoice_currency_rate or 1.0)

    def _pan_share(self, order, prices):
        """{line of the order: what this bill asks for it}, in the unit and the currency of
        the order"""
        self.ensure_one()
        result = {}
        for item in self._pan_match_lines():
            line = item.purchase_line_id._origin
            if line not in prices:
                continue
            share = result.setdefault(
                line, {"quantity": 0.0, "amount": 0.0, "slack": 0.0, "other": False}
            )
            rate = self._pan_rate(order, line)
            quantity = item.product_uom_id._compute_quantity(
                item.quantity, line.product_uom_id, round=False
            )
            # Half a cent on the subtotal. In another currency on the price of each too.
            slack = item.currency_id.rounding / 2 * rate
            if item.currency_id != order.currency_id:
                slack += (slack + order.currency_id.rounding / 2) * abs(item.quantity)
            share["quantity"] += quantity
            share["amount"] += item.price_subtotal * rate
            share["slack"] += slack
            share["other"] |= bool(item.product_id) and (
                item.product_id != line.product_id
            )
            share["rate"] = rate
        return result

    def _pan_credit_notes(self, shares, prices):
        """What posted credit notes take off.

        At the price of the order, or of the bill it reverses, a credit note takes back
        quantity. At another price it corrects the price of that bill, and nothing went
        back. Returns {line: quantity less} and {(bill, line): amount less}."""
        quantities, corrections = defaultdict(float), defaultdict(float)
        for note in self:
            if note.move_type != "in_refund" or note.state != "posted":
                continue
            bill = note.reversed_entry_id
            for line, share in shares[note].items():
                known = [prices[line]]
                reversed_share = shares.get(bill, {}).get(line)
                if reversed_share and reversed_share["quantity"]:
                    known.append(reversed_share["amount"] / reversed_share["quantity"])
                if any(
                    abs(share["amount"] - share["quantity"] * price)
                    <= share["slack"] + 1e-6
                    for price in known
                ):
                    quantities[line] -= share["quantity"]
                elif bill:
                    corrections[bill, line] += share["amount"]
        return quantities, corrections

    def _pan_check(self, line, share, before, corrected, price):
        """What is wrong with the lines of this bill for one line of the order"""
        self.ensure_one()
        unit = line.product_uom_id
        quantity, billed = share["quantity"], before + share["quantity"]
        kinds = []
        waits = line._pan_waits_for_receipt()
        if share["other"]:
            kinds.append("product")
        if line.order_id.state != "purchase":
            kinds.append("order")
        elif quantity > 0:
            if line.is_downpayment:
                if unit.compare(before, 0) > 0:
                    kinds.append("twice")
            elif unit.compare(billed, line.product_qty) > 0:
                kinds.append("ordered")
        if (
            quantity > 0
            and waits
            and unit.compare(billed, line.qty_received) > 0
            and unit.compare(billed, line.qty_received + line._pan_received_slack()) > 0
        ):
            none = unit.compare(line.qty_received - before, 0) <= 0
            kinds.append("none" if none else "part")
        expected = quantity * price
        amount = share["amount"] - corrected
        if self._pan_price_differs(amount - expected, expected, share):
            kinds.append("price")
        return {
            "kinds": kinds,
            "name": line.product_id.display_name or line.name,
            "line": line,
            "billed": quantity,
            "before": before,
            "received": line.qty_received if waits else None,
            "price": amount / quantity if quantity else 0.0,
            "ordered_at": price,
        }

    def _pan_price_differs(self, difference, expected, share):
        difference = abs(difference)
        if difference <= share["slack"] + 1e-6:
            return False
        company = self.company_id
        percent = company.pan_match_tolerance_percent
        amount = company.pan_match_tolerance_amount
        if not percent and not amount:
            return True
        # From the order's currency to that of the bill, and with its rate to ours
        ours = difference / (share["rate"] or 1.0) / (self.invoice_currency_rate or 1.0)
        return bool(
            (percent and difference > abs(expected) * percent / 100 + 1e-6)
            or (amount and company.currency_id.compare_amounts(ours, amount) > 0)
        )

    # Reason --------------------------------------------------------------------

    @api.depends(*DEPENDS)
    @api.depends_context("lang")
    def _compute_pan_should_be_paid_reason(self):
        for move, (_answer, problems) in self._pan_match().items():
            texts = [move._pan_problem_text(problem) for problem in problems]
            if (
                move.pan_three_way_match
                and move.move_type == "in_invoice"
                and move.state == "posted"
                and move.payment_state in NOTHING_LEFT
                and move.invoice_line_ids.purchase_line_id
            ):
                texts.insert(0, self.env._("Paid, or a payment is on its way."))
            move.pan_should_be_paid_reason = "\n".join(texts) or False

    def _pan_problem_text(self, problem):
        _ = self.env._
        name = (problem["name"] or "").split("\n")[0]
        if problem["kinds"] == ["loose"]:
            return _("%s: not on a purchase order.", name)
        if problem["kinds"] == ["advance"]:
            return _(
                "%(order)s: billed %(amount)s more than ordered, with the down payment.",
                order=name,
                amount=formatLang(
                    self.env, problem["too_much"], currency_obj=problem["currency"]
                ),
            )
        line = problem["line"]
        words = {
            "product": _("another product than ordered"),
            "order": _("the order is not confirmed"),
            "twice": _("this down payment was billed before"),
            "ordered": _("billed more than ordered"),
            "none": _("not received"),
            "part": _("received less than billed"),
            "price": _("another price than ordered"),
        }

        def number(value):
            digits = self.env["decimal.precision"].precision_get("Product Unit")
            value = round(value, digits)
            return formatLang(self.env, value, digits=0 if value % 1 == 0 else digits)

        def money(value):
            cents = round(value, 2)
            digits = 2 if abs(value - cents) < 0.00005 else 4
            currency = line.currency_id
            return f"{formatLang(self.env, value, digits=digits)} {currency.name}"

        facts = []
        if not line.is_downpayment:
            facts.append(_("Ordered %s", number(line.product_qty)))
        if problem["received"] is not None:
            facts.append(_("received %s", number(problem["received"])))
        billed = number(problem["billed"])
        facts.append(_("billed %s", billed) if facts else _("Billed %s", billed))
        if not line.product_uom_id.is_zero(problem["before"]):
            facts.append(
                _("on other bills and credit notes %s", number(problem["before"]))
            )
        if "price" in problem["kinds"]:
            facts.append(
                _(
                    "price %(price)s, ordered at %(ordered)s",
                    price=money(problem["price"]),
                    ordered=money(problem["ordered_at"]),
                )
            )
        unit = f" ({line.product_uom_id.name})" if line.product_uom_id else ""
        return _(
            "%(line)s, %(order)s: %(problems)s. %(facts)s%(unit)s.",
            line=name,
            order=line.order_id.name,
            problems=", ".join(words[kind] for kind in problem["kinds"]),
            facts=", ".join(facts),
            unit=unit,
        )
