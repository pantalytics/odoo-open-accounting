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
                move.with_context(pan_revaluation_reverse=True)._reverse_moves(
                    [
                        {
                            "date": move.date + timedelta(days=1),
                            "ref": self.env._("Reversal of %s", move.name),
                            "pan_revaluation": True,
                        }
                    ],
                    cancel=True,
                )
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
