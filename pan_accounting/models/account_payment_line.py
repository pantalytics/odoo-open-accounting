# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from markupsafe import Markup

from odoo import SUPERUSER_ID, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import format_amount, format_date

from ..locking import wait_for

ON_THE_WAY = ("draft", "open", "generated")


def names_with(group, company):
    """Whom to ask: the people with this right"""
    users = group.sudo().all_user_ids.filtered(
        lambda user: (
            user.active
            and not user.share
            and user.id != SUPERUSER_ID
            and company in user.company_ids
        )
    )
    return ", ".join(users[:3].mapped("name")) + (", ..." if users[3:] else "")


class AccountPaymentLine(models.Model):
    _inherit = "account.payment.line"

    # What the bill said when the amount of the line was set. An amount that somebody
    # lowered differs from it too, a bill that changed is one that no longer says this.
    bill_currency_id = fields.Many2one(
        "res.currency",
        "Currency of the Bill",
        compute="_compute_bill_terms",
        store=True,
        precompute=True,
        copy=False,
    )
    bill_open_amount = fields.Monetary(
        "Open When Added",
        currency_field="bill_currency_id",
        compute="_compute_bill_terms",
        store=True,
        precompute=True,
        copy=False,
    )
    bill_bank_id = fields.Many2one(
        "res.partner.bank",
        "Bank Account of the Bill",
        compute="_compute_bill_terms",
        store=True,
        precompute=True,
        copy=False,
    )
    bill_date_due = fields.Date(
        "Due When Confirmed",
        compute="_compute_bill_terms",
        store=True,
        precompute=True,
        copy=False,
    )
    bill_changed = fields.Boolean(compute="_compute_bill_changed")

    @api.depends("move_line_id")
    def _compute_bill_terms(self):
        for line in self:
            line.update(line._pan_bill_terms())

    def _compute_bill_changed(self):
        for line in self:
            line.bill_changed = line.order_id.state in ON_THE_WAY and bool(
                line._pan_bill_changed()
            )

    def _pan_open_now(self):
        """What is left of the bill, as an amount to pay (or to collect)"""
        self.ensure_one()
        amount = self.move_line_id.amount_residual_currency
        return -amount if self.order_id.payment_type == "outbound" else amount

    def _pan_bill_terms(self):
        self.ensure_one()
        item = self.move_line_id
        return {
            "bill_currency_id": item.currency_id.id,
            "bill_open_amount": self._pan_open_now(),
            "bill_bank_id": item.move_id.partner_bank_id.id,
            "bill_date_due": item.date_maturity,
        }

    def write(self, vals):
        """Who sets the amount, or the bank account, saw the bill as it is now"""
        result = super().write(vals)
        amount = {"amount_currency", "currency_id"} & set(vals)
        if amount or "partner_bank_id" in vals:
            for line in self.filtered("move_line_id"):
                terms = line._pan_bill_terms()
                keep = ["bill_currency_id", "bill_open_amount"] if amount else []
                if "partner_bank_id" in vals:
                    keep.append("bill_bank_id")
                super(AccountPaymentLine, line).write({key: terms[key] for key in keep})
        return result

    def _pan_bill_changed(self):
        """The bill has another amount open than when the line was made, another bank
        account, or another due date after the order was confirmed."""
        self.ensure_one()
        item, bill = self.move_line_id, self.move_line_id.move_id
        if not item or item.parent_state != "posted":
            return []
        changes = []
        open_now, currency = self._pan_open_now(), item.currency_id
        pays = format_amount(self.env, self.amount_currency, self.currency_id)
        if not self.bill_currency_id:
            # Added before this was kept, with less than what is open. Who knows why.
            if self.currency_id != currency or currency.compare_amounts(
                open_now, self.amount_currency
            ):
                changes.append(
                    self.env._(
                        "%(bill)s: %(now)s is open, payment line %(line)s pays %(pays)s.",
                        bill=bill.display_name,
                        now=format_amount(self.env, open_now, currency),
                        line=self.name,
                        pays=pays,
                    )
                )
        elif self.bill_currency_id != currency or currency.compare_amounts(
            open_now, self.bill_open_amount
        ):
            changes.append(
                self.env._(
                    "%(bill)s changed: %(then)s was open, now it is %(now)s. Payment line "
                    "%(line)s pays %(pays)s.",
                    bill=bill.display_name,
                    then=format_amount(
                        self.env, self.bill_open_amount, self.bill_currency_id
                    ),
                    now=format_amount(self.env, open_now, currency),
                    line=self.name,
                    pays=pays,
                )
            )
        order = self.order_id
        if (
            self.bill_currency_id
            and self.bank_account_required
            and order.payment_type == "outbound"
            and bill.move_type in ("in_invoice", "in_receipt")
            and bill.partner_bank_id != self.bill_bank_id
            and bill.partner_bank_id != self.partner_bank_id
        ):
            changes.append(
                self.env._(
                    "%(bill)s changed: it is to be paid to %(now)s, payment line %(line)s "
                    "pays to %(pays)s.",
                    bill=bill.display_name,
                    now=bill.partner_bank_id.acc_number
                    or self.env._("no bank account"),
                    line=self.name,
                    pays=self.partner_bank_id.acc_number
                    or self.env._("no bank account"),
                )
            )
        if (
            self.bill_date_due
            and order.state in ("open", "generated")
            and order.date_prefered == "due"
            and item.date_maturity != self.bill_date_due
        ):
            changes.append(
                self.env._(
                    "%(bill)s changed: it is due on %(now)s, payment line %(line)s pays "
                    "on %(pays)s.",
                    bill=bill.display_name,
                    now=format_date(self.env, item.date_maturity),
                    line=self.name,
                    pays=format_date(self.env, self.date),
                )
            )
        return changes

    def _pan_take_open(self):
        """As if the bill was added today. Returns what changed, to say so."""
        self.ensure_one()
        bill = self.move_line_id.move_id.display_name
        before = format_amount(self.env, self.amount_currency, self.currency_id)
        account = self.partner_bank_id
        if self.move_line_id.reconciled:
            text = self.env._(
                "%(bill)s: %(before)s taken off, nothing is open.",
                bill=bill,
                before=before,
            )
            self.unlink()
            return text
        chosen = account and account != self.bill_bank_id
        moved = self.move_line_id.move_id.partner_bank_id != self.bill_bank_id
        self._compute_payment_line()
        if moved or not chosen:
            self._compute_partner_bank_id()
        elif self.partner_bank_id != account:
            self.partner_bank_id = account
        super().write(self._pan_bill_terms())
        now = format_amount(self.env, self.amount_currency, self.currency_id)
        text = self.env._(
            "%(bill)s: from %(before)s to %(now)s.", bill=bill, before=before, now=now
        )
        if self.partner_bank_id != account:
            text += " " + self.env._(
                "Bank account from %(before)s to %(now)s.",
                before=account.acc_number or "-",
                now=self.partner_bank_id.acc_number or "-",
            )
        return text

    def _compute_partner_bank_id(self):
        """The bank account on a vendor's credit note is ours, to receive money on. Taken
        off a payment it goes with the bills, to the account they are paid to."""
        result = super()._compute_partner_bank_id()
        for line in self:
            bank = line.partner_bank_id
            if (
                bank
                and line.order_id.payment_type == "outbound"
                and line.move_line_id.move_id.move_type == "in_refund"
                and bank.partner_id == line.company_id.partner_id != line.partner_id
            ):
                paid_to = (line.order_id.payment_line_ids - line).filtered(
                    lambda ln, vendor=line.partner_id: ln.partner_id == vendor
                )
                accounts = paid_to.partner_bank_id or line.partner_id.bank_ids.sorted(
                    lambda account: not account.allow_out_payment
                )
                line.partner_bank_id = accounts[:1]
        return result

    def _pan_paid_already(self):
        """What changed since the line was added: the bill is no longer posted, there is
        another payment of it, or less left to pay than the line says."""
        self.ensure_one()
        item = self.move_line_id
        if not item:
            return False
        if item.parent_state != "posted":
            return self.env._(
                "%(bill)s is not posted. Remove payment line %(line)s, or post the bill.",
                bill=item.move_id.display_name,
                line=self.name,
            )
        others = (item.payment_line_ids - self).filtered(
            lambda ln: (
                ln.order_id == self.order_id
                or ln.order_id.state in ("open", "generated")
                or "in_process" in ln.payment_ids.mapped("state")
            )
        )
        registered = item.move_id.matched_payment_ids.filtered(
            lambda p: (
                p.state == "in_process" and not p.move_id and not p.payment_order_id
            )
        )
        too_much = (
            self.currency_id == item.currency_id
            and self.currency_id.compare_amounts(
                abs(self.amount_currency), abs(item.amount_residual_currency)
            )
            > 0
            and not self._pan_bill_changed()  # that says more
        )
        if others or registered or item.reconciled or too_much:
            return self.env._(
                "%(bill)s is paid already, or has less left to pay than payment line "
                "%(line)s says. Remove the line, or correct its amount.",
                bill=item.move_id.display_name,
                line=self.name,
            )
        return False

    def _pan_other_vendor(self):
        """The bill got another vendor, or the bank account another owner. A contact of
        the vendor is the vendor."""
        self.ensure_one()
        bill = self.move_line_id
        vendor = bill.partner_id.commercial_partner_id
        if self.order_id.payment_type != "outbound" or not vendor:
            return False
        paid = self.partner_id
        if self.bank_account_required and paid.commercial_partner_id == vendor:
            paid = self.partner_bank_id.partner_id or paid
        if paid.commercial_partner_id == vendor:
            return False
        return self.env._(
            "%(bill)s is of %(vendor)s, but payment line %(line)s pays %(paid)s. Remove "
            "the line and add the bill again.",
            bill=bill.move_id.display_name,
            vendor=vendor.display_name,
            line=self.name,
            paid=paid.display_name,
        )

    def _pan_account_refused(self):
        """The account to pay to was archived, or is not trusted any more"""
        self.ensure_one()
        bank = self.partner_bank_id
        method = self.order_id.payment_method_line_id.payment_method_id
        if (
            self.order_id.payment_type != "outbound"
            or not method.bank_account_required
            or not bank
            or (bank.active and bank.allow_out_payment)
        ):
            return False
        if bank.active:
            return self._pan_not_trusted()
        return self.env._(
            "Bank account %(account)s of %(vendor)s is archived. Set the order back to "
            "draft and choose another one.",
            account=bank.acc_number,
            vendor=self.partner_id.display_name,
        )

    def _pan_not_trusted(self):
        """In the words of the screen. Who may say that an account is right is not always
        who makes the payment order, and that stays so."""
        self.ensure_one()
        bank = self.partner_bank_id
        words = {
            "account": bank.acc_number,
            "vendor": self.partner_id.display_name,
            "field": bank._fields["allow_out_payment"]._description_string(self.env),
        }
        if bank._user_can_trust():
            return self.env._(
                "Bank account %(account)s of %(vendor)s is not trusted. Check the number "
                "and switch on %(field)s on the bank account.",
                **words,
            )
        group = self.env.ref("account.group_validate_bank_account").sudo()
        users = names_with(group, self.company_id)
        if not users:
            return self.env._(
                "Bank account %(account)s of %(vendor)s is not trusted. Nobody has the "
                "right %(right)s, to check the number and switch on %(field)s. An "
                "administrator can give it to somebody.",
                right=group.name,
                **words,
            )
        return self.env._(
            "Bank account %(account)s of %(vendor)s is not trusted. Ask somebody with the "
            "right %(right)s to check the number and switch on %(field)s on the bank "
            "account: %(users)s.",
            right=group.name,
            users=users,
            **words,
        )

    def _pan_errors(self):
        self.ensure_one()
        errors = [self._pan_paid_already(), self._pan_other_vendor()]
        if not any(errors):
            errors = self._pan_bill_changed()
        return [error for error in errors if error]

    def _draft2open_payment_line_check(self):
        checked = self.with_context(pan_trust_later=True)
        errors = super(AccountPaymentLine, checked)._draft2open_payment_line_check()
        bank = self.partner_bank_id
        if (
            self.bank_account_required
            and self.order_id.payment_type == "outbound"
            and bank
            and not bank.allow_out_payment
            and self.order_id._enforce_allow_out_payment()
        ):
            errors.append(self._pan_not_trusted())
        return errors + self._pan_errors()


class AccountPayment(models.Model):
    _inherit = "account.payment"

    def _pan_outstanding_items(self):
        """What is on its way from the bank, or was"""
        return self.move_id.line_ids.filtered(
            lambda item: (
                item.account_id == item.move_id.origin_payment_id.outstanding_account_id
            )
        )


class AccountPaymentOrder(models.Model):
    _inherit = "account.payment.order"

    @api.onchange("company_id", "payment_type")
    def _onchange_pan_no_method(self):
        text = self._pan_no_method(self.company_id, self.payment_type)
        if text:
            return {
                "warning": {"title": self.env._("No payment method"), "message": text}
            }
        return None

    @api.model
    def _pan_no_method(self, company, payment_type):
        """The payment methods come with the IBAN of the bank journal, and that is not for
        everybody who pays: say who fills it in."""
        methods = self.env["account.payment.method.line"].search_count(
            [
                ("payment_order_ok", "=", True),
                ("payment_type", "=", payment_type),
                ("company_id", "=", company.id),
            ],
            limit=1,
        )
        if methods or not company or not payment_type:
            return False
        if self.env["account.journal"].has_access("write"):
            return self.env._(
                "There is no payment method for this yet. Fill in the IBAN on the bank "
                "journal in euro first."
            )
        group = self.env.ref("account.group_account_manager")
        return self.env._(
            "There is no payment method for this yet. The IBAN on the bank journal in "
            "euro is filled in by an administrator of Accounting: %s.",
            names_with(group, company) or self.env._("nobody has that right yet"),
        )

    bill_changes = fields.Text("Changed Bills", compute="_compute_bill_changes")

    def _enforce_allow_out_payment(self):
        """The payment line says it itself, see _pan_not_trusted"""
        if self.env.context.get("pan_trust_later"):
            return False
        return super()._enforce_allow_out_payment()

    def _compute_bill_changes(self):
        for order in self:
            changes = []
            if order.state in ON_THE_WAY:
                for line in order.payment_line_ids:
                    changes += line._pan_bill_changed()
            order.bill_changes = "\n".join(changes)

    def _pan_lock(self, *states):
        """Nobody else is changing these orders or their invoices now: the second of two
        at once is told to start again, and then sees what the first one did. And a button
        on an old screen does nothing."""
        wait_for(self)
        wait_for(self.payment_line_ids.move_line_id.move_id)
        labels = dict(self._fields["state"]._description_selection(self.env))
        for order in self:
            if order.state not in states:
                raise UserError(
                    self.env._(
                        "Order %(order)s is in status %(state)s already. Reload the page.",
                        order=order.name,
                        state=labels[order.state],
                    )
                )

    def _pan_refuse(self, errors):
        if not errors:
            return
        if any(line._pan_bill_changed() for line in self.payment_line_ids):
            errors.append(
                self.env._("Take Open Amounts puts what is open now on the order.")
            )
        raise UserError("\n".join(errors))

    def draft2open(self):
        """All that is wrong with the bills at once, and what to do about it"""
        self._pan_lock("draft")
        for order in self:
            order._pan_refuse(
                [
                    error
                    for ln in order.payment_line_ids
                    if ln._pan_bill_changed()
                    for error in ln._pan_errors()
                ]
            )
        result = super().draft2open()
        for line in self.payment_line_ids.filtered("move_line_id"):
            line.bill_date_due = line.move_line_id.date_maturity
        return result

    def open2generated(self):
        """Last look before the file for the bank is made."""
        self.ensure_one()
        self._pan_lock("open")
        errors = []
        for ln in self.payment_line_ids:
            errors += ln._pan_errors()
            if error := ln._pan_account_refused():
                errors.append(error)
        self._pan_refuse(errors)
        return super().open2generated()

    def generated2uploaded(self):
        self._pan_lock("generated")
        return super().generated2uploaded()

    def action_cancel(self):
        """Also after the upload: the bank can refuse a file. Not when the bank paid, as
        the bills would be open again."""
        self._pan_lock("draft", "open", "generated", "uploaded")
        for order in self:
            items = order.payment_ids._pan_outstanding_items()
            if items.matched_debit_ids or items.matched_credit_ids:
                raise UserError(
                    self.env._(
                        "Order %s is matched with the bank statement. Undo that first.",
                        order.name,
                    )
                )
        return super().action_cancel()

    def cancel2draft(self):
        self._pan_lock("cancel")
        return super().cancel2draft()

    def action_take_open_amounts(self):
        """The bills that changed go on the order as they are now. What somebody lowered
        for a bill that did not change stays. A confirmed order goes back to draft: the
        new amounts have to be confirmed as well."""
        self.ensure_one()
        if self.state not in ("draft", "open"):
            raise UserError(
                self.env._(
                    "%s has its file already. Cancel it to change it.",
                    self.display_name,
                )
            )
        lines = self.payment_line_ids.filtered(
            lambda line: line._pan_bill_changed() and not line._pan_other_vendor()
        )
        if not lines:
            return
        if self.state == "open":
            self.action_cancel()
            self.cancel2draft()
        changes = [line._pan_take_open() for line in lines]
        self.message_post(
            body=Markup("<br/>").join([self.env._("Open amounts taken:"), *changes])
        )


class AccountMoveLine(models.Model):
    _inherit = "account.move.line"

    def unlink(self):
        """A bill with fewer instalments, or a deleted one: say which order it is on"""
        for line in self.sudo().payment_line_ids[:1]:
            raise UserError(
                self.env._(
                    "%(bill)s is on payment order %(order)s. Take it off the order first.",
                    bill=line.move_line_id.move_id.display_name,
                    order=line.order_id.display_name,
                )
            )
        return super().unlink()
