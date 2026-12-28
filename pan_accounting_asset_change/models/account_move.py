# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, models
from odoo.exceptions import UserError


class AccountMove(models.Model):
    _inherit = "account.move"

    def _pan_check_asset_change(self):
        """Taken back here, the asset would not know."""
        if self.env.context.get("pan_asset_change_undo") or not self:
            return
        change = (
            self.env["pan.asset.change"]
            .sudo()
            .search([("move_id", "in", self.ids), ("state", "=", "done")], limit=1)
        )
        if change:
            raise UserError(
                self.env._(
                    "%(entry)s belongs to a change of the asset %(asset)s. Undo the "
                    "change on the asset.",
                    entry=change.move_id.display_name,
                    asset=change.asset_id.display_name,
                )
            )

    def button_draft(self):
        self._pan_check_asset_change()
        return super().button_draft()

    def button_cancel(self):
        self._pan_check_asset_change()
        return super().button_cancel()

    def _reverse_moves(self, default_values_list=None, cancel=False):
        self._pan_check_asset_change()
        return super()._reverse_moves(default_values_list, cancel)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_asset_change(self):
        self._pan_check_asset_change()
