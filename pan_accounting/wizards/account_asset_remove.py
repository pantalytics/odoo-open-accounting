# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import models
from odoo.exceptions import UserError


class AccountAssetRemove(models.TransientModel):
    _inherit = "account.asset.remove"

    def remove(self):
        asset = self.env["account.asset"].browse(self.env.context.get("active_id"))
        if asset.state == "removed":
            raise UserError(
                self.env._("%s is removed already.", asset.display_name),
            )
        return super().remove()

    def _get_removal_data(self, asset, residual_value):
        """The salvage value is not depreciated, and leaves the books with the asset. OCA
        left it on the asset account, and the loss was that much too low."""
        salvage = asset.purchase_value - asset.depreciation_base
        currency = asset.company_id.currency_id
        if currency.is_zero(salvage):
            return super()._get_removal_data(asset, residual_value)
        commands = super()._get_removal_data(asset, residual_value + salvage)
        profile = asset.profile_id
        for account, amount in (
            (profile.account_depreciation_id, salvage),
            (profile.account_asset_id, -salvage),
        ):
            vals = next(
                (c[2] for c in commands if c[2]["account_id"] == account.id), None
            )
            if vals is None:
                # Nothing depreciated but the amount of the salvage value
                vals = {
                    "name": asset.name,
                    "account_id": account.id,
                    "partner_id": asset.partner_id.id,
                    "asset_id": asset.id,
                    "debit": 0.0,
                    "credit": 0.0,
                }
                commands.append((0, 0, vals))
            balance = currency.round(vals["debit"] - vals["credit"] + amount)
            vals.update(debit=max(balance, 0.0), credit=max(-balance, 0.0))
        return commands


class WizAssetMoveReverse(models.TransientModel):
    _inherit = "wiz.asset.move.reverse"

    def reverse_move(self):
        """OCA posted the reversal a second time, which Odoo refuses, and an empty journal
        was an error."""
        move = self.line_id.move_id
        reversal = (
            self.env["account.move.reversal"]
            .with_context(active_model="account.move", active_ids=move.ids)
            .create(
                {
                    "date": self.date_reversal,
                    "reason": self.reason,
                    "journal_id": (self.journal_id or move.journal_id).id,
                }
            )
        )
        reversal.with_context(allow_asset=True).reverse_moves()
        reversal.new_move_ids.filtered(lambda m: m.state == "draft").action_post()
        self.line_id.with_context(
            unlink_from_asset=True
        ).update_asset_line_after_unlink_move()
        return True
