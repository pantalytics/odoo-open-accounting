# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from markupsafe import Markup

from odoo import api, models


class AccountAccount(models.Model):
    _inherit = "account.account"

    def write(self, vals):
        """A new asset profile is also the one of its asset account. A bookkeeper makes
        profiles, and changes nothing else of an account."""
        if (
            set(vals) == {"asset_profile_id"}
            and not self.env.su
            and self.env["account.asset.profile"].has_access("create")
        ):
            self.check_access("read")
            profile = self.env["account.asset.profile"].browse(vals["asset_profile_id"])
            profile.check_access("write")
            self = self.sudo()
        return super().write(vals)


class AccountAssetProfile(models.Model):
    _inherit = "account.asset.profile"

    @api.model
    def get_empty_list_help(self, help_message):
        """Without a profile there is no asset. The action is read with all rights, so ask
        for the group."""
        bookkeeper = self.env.user.has_group("account.group_account_user")
        if help_message or not bookkeeper:
            return super().get_empty_list_help(help_message)
        return Markup(
            '<p class="o_view_nocontent_smiling_face">%s</p><p>%s</p>'
            '<a type="action" class="btn btn-primary" data-model="%s" '
            'data-method="action_pan_new">%s</a>'
        ) % (
            self.env._("Create an asset profile"),
            self.env._(
                "A profile has the accounts and the number of years of a kind of asset, "
                "as computers or vans."
            ),
            self._name,
            self.env._("New Asset Profile"),
        )

    @api.model
    def action_pan_new(self):
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("New Asset Profile"),
            "res_model": self._name,
            "views": [(False, "form")],
        }
