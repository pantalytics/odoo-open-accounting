# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from datetime import timedelta

from odoo import models
from odoo.exceptions import UserError
from odoo.tools import format_date


class AccountAssetRemove(models.TransientModel):
    _inherit = "account.asset.remove"

    def remove(self):
        """An asset goes with what its value was increased with. Each gets a part of the
        price by its value, so that all have a profit or all have a loss."""
        asset = self.env["account.asset"].browse(self.env.context.get("active_id"))
        others = asset._pan_family().filtered(lambda a: a.state in ("open", "close"))
        others -= asset
        if not others:
            return super().remove()
        currency = asset.currency_id
        values = {a: a._pan_book_value(self.date_remove) for a in others}
        total = asset._pan_book_value(self.date_remove) + sum(values.values())
        left, moves = self.sale_value, []
        for other, value in values.items():
            part = currency.round(self.sale_value * value / total) if total else 0.0
            left -= part
            wizard = self.copy({"sale_value": part}).with_context(
                active_id=other.id,
                active_ids=other.ids,
                early_removal=bool(other.value_residual),
            )
            moves += wizard.remove()["domain"][0][2:]
        self.sale_value = currency.round(left)
        action = super().remove()
        moves += action["domain"][0][2:]
        return {**action, "domain": [("id", "in", moves)]}

    def _prepare_early_removal(self, asset):
        """OCA counts the days since the line before, also the days on hold."""
        if not asset.pan_schedule:
            return super()._prepare_early_removal(asset)
        day = self.date_remove
        lines = asset._pan_regular_lines()
        posted = lines.filtered(lambda line: line._pan_is_posted())
        waiting = lines - posted
        late = waiting.filtered(lambda line: line.pan_date_to < day)[1:]
        if waiting and (late or waiting[0].line_date < day):
            raise UserError(
                self.env._(
                    "Post the depreciation up to %s first.",
                    format_date(self.env, (late or waiting)[0].line_date),
                )
            )
        currency = asset.currency_id
        gone = currency.round(asset.value_residual - self._pan_left(asset, day))
        if waiting and gone:
            last = day - timedelta(days=1)
            waiting[0].write(
                {
                    "amount": gone,
                    "line_date": last,
                    "pan_date_to": last,
                    "line_days": (last - waiting[0].pan_date_from).days + 1,
                }
            )
            waiting[0].create_move()
            waiting -= waiting[0]
        waiting.unlink()
        return asset.value_residual

    def _pan_left(self, asset, day):
        """What is left on a day to depreciate"""
        salvage = asset.purchase_value - asset.depreciation_base
        return asset._pan_book_value(day) - salvage
