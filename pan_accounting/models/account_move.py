# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from collections import defaultdict

from markupsafe import Markup

from odoo import api, fields, models
from odoo.exceptions import UserError

from ..locking import CONFLICT, try_again
from .flow_fields import checked_values, refuse


class AccountMove(models.Model):
    _inherit = "account.move"

    pan_has_asset_profile = fields.Boolean(compute="_compute_pan_has_asset_profile")

    @api.depends("invoice_line_ids.asset_profile_id")
    def _compute_pan_has_asset_profile(self):
        """What is saved: another column while somebody types takes the cursor away"""
        for move in self:
            lines = move._origin.invoice_line_ids
            move.pan_has_asset_profile = bool(lines.asset_profile_id)

    def _pan_flow_fields(self):
        """What says which record made this entry: see pan.flow.fields"""
        return set()

    @api.model_create_multi
    def create(self, vals_list):
        return super().create(checked_values(self, vals_list))

    def write(self, vals):
        if not self.env.su and self._pan_flow_fields() & set(vals):
            refuse(self.env)
        return super().write(vals)

    def create_account_payment_line(self):
        """Add to Payment Order: a bill without a payment method takes the company's
        SEPA credit transfer, instead of an error on every bill of a new vendor. So does
        a credit note, that is taken off what the vendor gets.
        A bill with a payment on its way is refused: OCA looks at open orders only."""
        paid = self.filtered(
            lambda m: (
                m.state == "posted"
                and m.is_invoice(include_receipts=True)
                and m.payment_state not in ("not_paid", "partial")
            )
        )
        if paid:
            raise UserError(
                self.env._(
                    "These are paid, blocked or have a payment that is not matched with "
                    "the bank yet: %s.",
                    ", ".join(paid.mapped("display_name")),
                )
            )
        for move in self.filtered(
            lambda m: (
                m.state == "posted"
                and m.move_type in ("in_invoice", "in_refund")
                and not m.preferred_payment_method_line_id
            )
        ):
            line = self.env["account.payment.method.line"].search(
                [
                    ("company_id", "=", move.company_id.id),
                    ("payment_type", "=", "outbound"),
                    ("code", "=", "sepa_credit_transfer"),
                ],
                limit=1,
            )
            if line:
                # Odoo puts the vendor's first account on the bill with that
                account = move.partner_bank_id
                move.preferred_payment_method_line_id = line
                if account and move.partner_bank_id != account:
                    move.partner_bank_id = account
        for move in self:
            if not move.preferred_payment_method_line_id:
                text = self.env["account.payment.order"]._pan_no_method(
                    move.company_id, "inbound" if move.is_inbound() else "outbound"
                )
                if text:
                    raise UserError(text)
        before = self.line_ids.payment_line_ids
        moves = self.with_context(pan_own_order_message=True)
        action = super(AccountMove, moves).create_account_payment_line()
        for move in self:
            for order in (move.line_ids.payment_line_ids - before).order_id:
                link = order._get_html_link()
                move.message_post(
                    body=self.env._("Added to payment order %s", link)
                    if order.payment_type == "outbound"
                    else self.env._("Added to collection order %s", link)
                )
        return action

    def message_post(self, **kwargs):
        """OCA's message on a payment order shows its HTML as text"""
        if self.env.context.get(
            "pan_own_order_message"
        ) and "data-oe-model=account.payment.order" in str(kwargs.get("body")):
            return self.env["mail.message"]
        return super().message_post(**kwargs)

    def _get_payment_order_communication_direct(self):
        """A bill without a number of the vendor: ours, and its date. Of a payment or a
        correction that was taken off, the vendor has nothing to look up."""
        text = self.payment_reference or self.ref
        if text or self.is_sale_document(include_receipts=True):
            return super()._get_payment_order_communication_direct()
        if not self.is_purchase_document(include_receipts=True):
            return ""
        return f"{self.name} {(self.invoice_date or self.date).isoformat()}"

    def _get_payment_order_communication_full(self):
        return " ".join(super()._get_payment_order_communication_full().split())

    # Assets --------------------------------------------------------------------

    def _pan_with_asset_rights(self):
        """Who may only invoice may not change assets. Posting a bill for a machine still
        makes its asset, and resetting that bill still takes it away."""
        if self.env.su or self.env["account.asset"].has_access("write"):
            return self
        if not self.line_ids.filtered(lambda ln: ln.asset_profile_id or ln.asset_id):
            return self
        self.check_access("write")
        return self.sudo()

    def action_post(self):
        """OCA makes the assets here, and here only: not for a bill confirmed from the
        list, or posted on its date. So it is told not to, and _post makes them."""
        if not self.env.context.get("skip_asset_creation_on_post"):
            self = self.with_context(
                skip_asset_creation_on_post=True, pan_make_assets=True
            )
        return super().action_post()

    def _post(self, soft=True):
        posted = super()._post(soft)
        context = self.env.context
        if context.get("pan_make_assets") or not context.get(
            "skip_asset_creation_on_post"
        ):
            for move in posted:
                move._pan_with_asset_rights()._pan_make_assets()
        return posted

    def _autopost_draft_entries(self, batch_size=100):
        """Somebody works on one of these entries: the others would wait a day for it"""
        try:
            return super()._autopost_draft_entries(batch_size)
        except CONFLICT:
            self.env.cr.rollback()
            try_again(self.env)

    def _pan_make_assets(self):
        self.ensure_one()
        lines = self.line_ids.filtered(
            lambda ln: ln.asset_profile_id and not ln.tax_line_id and not ln.asset_id
        )
        if not lines or self._pan_takes_asset_back(lines):
            return
        Asset = (
            self.env["account.asset"]
            .with_company(self.company_id)
            .with_context(create_asset_from_move_line=True, move_id=self.id)
        )
        for line in lines:
            if not line.name:
                raise UserError(
                    self.env._(
                        "%s: fill in the label of the line, it becomes the name of the "
                        "asset.",
                        self.display_name,
                    )
                )
            asset = Asset.create(self._prepare_asset_vals(line))
            asset.analytic_distribution = line.analytic_distribution
            line.with_context(
                allow_asset=True, allow_asset_removal=True
            ).asset_id = asset
        self.message_post(
            body=self.env._(
                "This made the assets: %s",
                Markup(", ").join(a._get_html_link() for a in lines.asset_id),
            )
        )

    def _pan_takes_asset_back(self, lines):
        """The whole bill of a machine is reversed: its draft asset goes, and the credit
        note does not make a negative one."""
        bill = self.reversed_entry_id
        if (
            not bill.is_purchase_document()
            or self.currency_id != bill.currency_id
            or self.currency_id.compare_amounts(self.amount_total, bill.amount_total)
        ):
            return False
        assets = bill.line_ids.asset_id
        if any(asset.state != "draft" for asset in assets):
            return False
        assets.unlink()
        lines.asset_profile_id = False
        return True

    def button_draft(self):
        return super(AccountMove, self._pan_with_asset_rights()).button_draft()

    def _reverse_move_vals(self, default_values, cancel=True):
        return super(AccountMove, self._pan_with_asset_rights())._reverse_move_vals(
            default_values, cancel
        )

    def _reverse_moves(self, default_values_list=None, cancel=False):
        reversals = super()._reverse_moves(default_values_list, cancel)
        for move, reversal in zip(self, reversals, strict=True):
            if any(move.line_ids.mapped("pan_no_cash")):
                reversal.line_ids.sudo().pan_no_cash = True
        return reversals

    def _pan_backs(self):
        """What reverses these. Anybody can say of an own invoice that it reverses an
        entry: then it does not."""
        return self.reversal_move_ids.filtered(
            lambda back: (
                (back.move_type == "entry")
                == (back.reversed_entry_id.move_type == "entry")
                and back.company_id == back.reversed_entry_id.company_id
            )
        )

    def _pan_reversals(self):
        """The posted entries that reverse these, that reverse those, and so on"""
        found, level = self.browse(), self
        while level := level._pan_backs() - found:
            found |= level
        return found.filtered(lambda move: move.state == "posted")

    def _pan_is_reversed(self):
        """Whether nothing is left of it. Not when only a part was reversed, or when the
        reversal was reversed itself."""
        self.ensure_one()

        def left(moves):
            totals = defaultdict(float)
            for item in moves.line_ids:
                totals[item.account_id] += item.balance
            return any(
                not self.company_currency_id.is_zero(total) for total in totals.values()
            )

        reversals = self._pan_reversals()
        if not reversals:
            return False
        if left(self):
            return not left(self | reversals)
        # Its amounts say nothing: both sides are on one account
        return any(
            move.state == "posted" and not move._pan_is_reversed()
            for move in self._pan_backs()
        )

    def _pan_take_back(self, companies=None):
        """Take entries that the app made itself out of the books again. What may go is
        deleted, or cancelled when the audit trail wants to keep it. What must stay is
        reversed on its own day, or on the first open day after it.
        Core refuses to delete an entry in the middle of the numbers for all but the
        manager; these are not entries that somebody typed, so here that does not count.
        An invoice is never one of them, nor is an entry of another company.
        """
        moves = self.exists().filtered(
            lambda move: (
                move.state != "cancel"
                and move.move_type == "entry"
                and (companies is None or move.company_id in companies)
                and (move.state != "posted" or not move._pan_is_reversed())
            )
        )
        if not moves:
            return
        # One that is reversed for a part goes with what took back that part
        moves |= moves._pan_reversals()
        moves = moves.with_context(force_delete=True)
        # A reversal that never got posted took nothing back
        drafts = (moves._pan_backs() | moves).filtered(
            lambda move: move.state == "draft"
        )
        kept = drafts.filtered(lambda move: move._is_protected_by_audit_trail())
        if kept:
            kept.button_cancel()
        (drafts - kept).unlink()
        posted = moves.exists().filtered(lambda move: move.state == "posted")
        fixed = posted.filtered(lambda move: not move._can_be_unlinked())
        (posted - fixed)._unlink_or_reverse()
        if fixed:
            fixed._reverse_moves([{"date": move.date} for move in fixed], cancel=True)


class AccountMoveLine(models.Model):
    _inherit = "account.move.line"

    # Of an entry that only changes what something is worth. The cash flow statement
    # leaves such an entry out: all of its items, or it does not add up.
    pan_no_cash = fields.Boolean("Change in Value Only", readonly=True, copy=False)

    def _pan_flow_fields(self):
        """See pan.flow.fields"""
        return {"pan_no_cash"}

    @api.model_create_multi
    def create(self, vals_list):
        return super().create(checked_values(self, vals_list))

    def write(self, vals):
        if not self.env.su and self._pan_flow_fields() & set(vals):
            refuse(self.env)
        return super().write(vals)

    def _pan_set_no_cash(self):
        """Not when it was paid after all: then it is as any other entry"""
        for items in self.move_id.mapped("line_ids").grouped("move_id").values():
            if "asset_cash" not in items.account_id.mapped("account_type"):
                items.sudo().pan_no_cash = True
