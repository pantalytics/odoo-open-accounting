# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

import logging
import re
from datetime import timedelta

from odoo import fields, models
from odoo.exceptions import UserError
from odoo.tools import html2plaintext

_logger = logging.getLogger(__name__)

# Without a reference: how many days around the collection date the money can come in
DAYS_BEFORE, DAYS_AFTER = 1, 7
# What a bank may keep for a return when it does not say how much that is
MOST_CHARGES = 25.0
# As in the /RTRN/MS03/ of MT940
RETURN_CODE = re.compile(r"\b(?:RTRN|RRC|RSN)\b\W{1,3}([A-Z]{2}\d{2}|[A-Z]{4})\b")


def names(text, reference):
    """Whether the text has this reference as a whole. Banks put spaces and line ends
    where they like, and leave out what is not a letter or a number."""
    chars = [re.escape(char) for char in reference.upper() if char.isalnum()]
    if len(chars) < 5:
        return False
    pattern = r"(?<![A-Z0-9])" + r"[^A-Z0-9]*".join(chars) + r"(?![A-Z0-9])"
    return bool(re.search(pattern, text))


class AccountBankStatementLine(models.Model):
    _inherit = "account.bank.statement.line"

    pan_end_to_end = fields.Char(string="End-to-End Reference", readonly=True)
    pan_file_reference = fields.Char(string="Payment File Reference", readonly=True)
    pan_return_code = fields.Char(string="Return Code", readonly=True)
    pan_return_charges = fields.Monetary(
        string="Return Charges", currency_field="currency_id", readonly=True
    )

    def _pan_bank_text(self):
        self.ensure_one()
        parts = (
            self.payment_ref,
            self.ref,
            self.pan_end_to_end,
            self.pan_file_reference,
            html2plaintext(self.narration or ""),
        )
        return "\n".join(part for part in parts if part).upper()

    def _pan_same(self, amount, items):
        """Whether these are the amount of this line"""
        currency = self.journal_id.currency_id or self.company_id.currency_id
        total = sum(items.mapped("amount_residual_currency"))
        return bool(items) and currency.compare_amounts(total, amount) == 0

    # The money that came in -----------------------------------------------------------

    def _pan_find_collection(self):
        """(items, certain) of the collections in this line. The bank books what it
        collected on one day in one amount, or all of an order, or each payment. Certain is
        what it names and what adds up."""
        nothing = self.env["account.move.line"], False
        payments = self.env["account.payment"].search(
            [
                ("company_id", "=", self.company_id.id),
                ("journal_id", "=", self.journal_id.id),
                ("payment_order_id.state", "=", "uploaded"),
                ("payment_method_id.code", "=", "sepa_direct_debit"),
                ("is_matched", "=", False),
            ]
        )

        def items_of(some):
            """What was rejected before the day itself is not in the amount"""
            items = some._pan_outstanding_items().filtered(lambda i: not i.reconciled)
            if self._pan_same(self.amount, items):
                return items
            back = some.pan_return_id._pan_outstanding_items()
            items |= back.filtered(lambda i: not i.reconciled)
            return items if self._pan_same(self.amount, items) else items.browse()

        text = self._pan_bank_text()
        found = {}
        by_lot = payments.grouped("payment_lot_id")
        by_day = payments.grouped(lambda p: (p.payment_order_id, p.date))
        by_order = payments.grouped("payment_order_id")
        for groups, reference in (
            (by_lot, lambda key: key.name),
            (by_day, lambda key: key[0].name),
            (by_order, lambda key: key.name),
            (payments.grouped("id"), lambda key: payments.browse(key).memo),
        ):
            named = set()
            for key, some in groups.items():
                if items := items_of(some):
                    found.setdefault(items, some)
                    if names(text, reference(key)):
                        named.add(items)
            if len(named) == 1:
                return named.pop(), True
        near = [
            items
            for items, some in found.items()
            if all(
                payment.date - timedelta(days=DAYS_BEFORE)
                <= self.date
                <= payment.date + timedelta(days=DAYS_AFTER)
                for payment in some
            )
        ]
        return (near[0], False) if len(near) == 1 and not self.partner_id else nothing

    # The money that went back ---------------------------------------------------------

    def _pan_find_return(self):
        """(items, certain) of a return that is registered and not matched yet"""
        payments = self.env["account.payment"].search(
            [
                ("company_id", "=", self.company_id.id),
                ("journal_id", "=", self.journal_id.id),
                ("pan_return_id.state", "=", "done"),
            ]
        )
        text, found = self._pan_bank_text(), []
        for returned, some in payments.grouped("pan_return_id").items():
            items = returned._pan_outstanding_items().filtered(
                lambda item: not item.reconciled
            )
            if self._pan_same(self.amount, items):
                if any(names(text, payment.memo or "") for payment in some):
                    return items, True
                found.append(items)
        if len(found) == 1:
            return found[0], False
        return self.env["account.move.line"], False

    def _pan_returned_payment(self):
        """The collection that the bank took back with this line"""
        text = self._pan_bank_text()
        payments = self.env["account.payment"].search(
            [
                ("company_id", "=", self.company_id.id),
                ("journal_id", "=", self.journal_id.id),
                ("payment_order_id.state", "=", "uploaded"),
                ("payment_method_id.code", "=", "sepa_direct_debit"),
                ("pan_return_id", "=", False),
                ("amount", "<=", -self.amount),
            ]
        )
        # The reference in the file goes before what is written somewhere in the text
        payment = payments.filtered(lambda p: p.memo == self.pan_end_to_end)
        payment = payment or payments.filtered(lambda p: names(text, p.memo or ""))
        return payment if len(payment) == 1 else payments.browse()

    def _pan_register_return(self):
        """The bank says which collection it took back: book that, with its fee"""
        self.ensure_one()
        nothing = self.env["account.move.line"]
        payment = self._pan_returned_payment()
        if not payment:
            return nothing
        currency = payment.currency_id
        fee = currency.round(-self.amount - payment.amount)
        given = self.pan_return_charges
        if fee and (
            currency.compare_amounts(fee, given) if given else fee > MOST_CHARGES
        ):
            return nothing
        code = self.pan_return_code
        if not code and (match := RETURN_CODE.search(self._pan_bank_text())):
            code = match[1]
        Reason = self.env["payment.return.reason"]
        reason = Reason.search([("code", "=", code)], limit=1) if code else Reason
        try:
            with self.env.cr.savepoint():
                returned = self.env["payment.return"]._pan_register(
                    payment,
                    self.date,
                    reason=reason,
                    fee=fee,
                    info=code if not reason else None,
                )
        except UserError as error:
            _logger.info("Return on bank line %s not registered: %s", self.id, error)
            return nothing
        return returned._pan_outstanding_items()

    # Matching --------------------------------------------------------------------------

    def _do_auto_reconcile_invoices(self):
        """What came in from a collection or went back is matched first: the text of the
        bank names invoices too."""
        only_certain = self.env.context.get("pan_auto_reconcile")
        journals = self.env["account.payment"]._read_group(
            [
                ("journal_id", "in", self.journal_id.ids),
                ("payment_order_id.state", "=", "uploaded"),
                ("payment_method_id.code", "=", "sepa_direct_debit"),
            ],
            ["journal_id"],
        )
        journals = self.journal_id.browse([journal.id for (journal,) in journals])
        taken, done = self.browse(), self.browse()
        for line in self.filtered(
            lambda ln: ln.amount and ln.journal_id in journals
        ).sorted(lambda ln: (ln.amount < 0, ln.date, ln.id)):
            if line.amount > 0:
                items, certain = line._pan_find_collection()
            else:
                items, certain = line._pan_find_return()
                if only_certain and not certain:
                    if fresh := line._pan_register_return():
                        items, certain = fresh, True
            if items and (certain or not only_certain):
                taken |= line
                if line._pan_put(items):
                    done |= line
        rest, others = super(
            AccountBankStatementLine, self - taken
        )._do_auto_reconcile_invoices()
        return rest | (taken - done), done | others

    def _pan_put(self, items):
        """Ready to reconcile with these; whether nothing is left over"""
        self.ensure_one()
        self.reconcile_data_info = self._default_reconcile_data()
        for item in items.sorted(lambda item: item.balance * self.amount > 0):
            self._add_account_move_line(item)
        return self.reconcile_data_info.get("can_reconcile")
