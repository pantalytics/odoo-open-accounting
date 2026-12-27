# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from datetime import timedelta

from odoo import fields, models
from odoo.exceptions import UserError


class AccountMove(models.Model):
    _inherit = "account.move"

    pan_revaluation = fields.Boolean(
        string="Currency Revaluation", readonly=True, copy=False
    )

    def _pan_flow_fields(self):
        return super()._pan_flow_fields() | {"pan_revaluation"}

    def _pan_revaluation_entries(self):
        """The entries at the closing rate, without those that take them back the day
        after"""
        return self.filtered(
            lambda move: (
                move.pan_revaluation and not move.reversed_entry_id.pan_revaluation
            )
        )

    def _post(self, soft=True):
        """A posted revaluation always has its reversal on the next day."""
        posted = super()._post(soft)
        for move in posted._pan_revaluation_entries():
            if not move.reversal_move_ids.filtered(
                lambda back: back.pan_revaluation and back.state == "posted"
            ):
                move.line_ids.remove_move_reconcile()
                back = move.with_context(pan_revaluation_reverse=True)._reverse_moves(
                    [
                        {
                            "date": move.date + timedelta(days=1),
                            "ref": self.env._("Reversal of %s", move.name),
                        }
                    ]
                )
                # Before it is posted: that matches the items one by one
                back.sudo().pan_revaluation = True
                back.with_context(move_reverse_cancel=True)._post(soft=False)
        return posted

    def _reverse_moves(self, default_values_list=None, cancel=False):
        if not self.env.context.get("pan_revaluation_reverse"):
            for move in self.filtered("pan_revaluation"):
                raise UserError(
                    self.env._(
                        "%(entry)s is reversed already by %(other)s.",
                        entry=move.display_name,
                        other=(move.reversed_entry_id | move.reversal_move_ids)[
                            :1
                        ].display_name,
                    )
                )
        return super()._reverse_moves(default_values_list, cancel)

    def _reconcile_reversed_moves(self, reverse_moves, move_reverse_cancel):
        """Each item with its own reversal. All of an account at once would match one
        partner with another, on the day of the closing."""
        others, others_back = self.browse(), self.browse()
        for move, back in zip(self, reverse_moves, strict=True):
            if not back.pan_revaluation:
                others, others_back = others + move, others_back + back
                continue
            left = back.line_ids
            for item in move.line_ids:
                match = left.filtered(
                    lambda line, item=item: (
                        line.account_id == item.account_id
                        and line.currency_id == item.currency_id
                        and line.partner_id == item.partner_id
                        and line.balance == -item.balance
                    )
                )[:1]
                left -= match
                if match and (
                    item.account_id.reconcile
                    or item.account_type in ("asset_cash", "liability_credit_card")
                ):
                    (item + match).reconcile()
        if others:
            super(AccountMove, others)._reconcile_reversed_moves(
                others_back, move_reverse_cancel
            )
        return reverse_moves

    def button_draft(self):
        entries = self._pan_revaluation_entries()
        backs = self.filtered("pan_revaluation") - entries
        if not self.env.context.get("force_delete"):
            for back in backs:
                if back.reversed_entry_id.state == "posted" and (
                    back.reversed_entry_id not in self
                ):
                    raise UserError(
                        self.env._(
                            "Reset %s to draft, this entry goes with it.",
                            back.reversed_entry_id.display_name,
                        )
                    )
        result = super().button_draft()
        entries.reversal_move_ids.filtered("pan_revaluation")._pan_take_back()
        return result
