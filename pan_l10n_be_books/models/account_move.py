# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, fields, models
from odoo.exceptions import UserError


class AccountMove(models.Model):
    _inherit = "account.move"

    # The return that has the entry. A closed return keeps its entries, whatever day
    # somebody gives them later.
    pan_be_vat_return_id = fields.Many2one(
        "pan.l10n.be.vat.return",
        string="Belgian VAT Return",
        readonly=True,
        copy=False,
        index="btree_not_null",
        ondelete="restrict",
    )

    @api.model_create_multi
    def create(self, vals_list):
        name = "pan_be_vat_return_id"
        given = self._defaults_given().get(name)
        for vals in [*vals_list, {name: given} if given else {}]:
            self._check_be_vat_return(vals)
        if given:  # a default of the user is not for the entry of a button
            vals_list = [{name: False, **vals} for vals in vals_list]
        return super().create(vals_list)

    def _defaults_given(self):
        """From the context, and from what a user keeps as an own default"""
        return {
            **self.env["ir.default"]._get_model_defaults(self._name),
            **{
                key.removeprefix("default_"): value
                for key, value in self.env.context.items()
                if key.startswith("default_")
            },
        }

    def _check_be_vat_return(self, vals):
        """Closing a return puts its entries on it, nobody else does"""
        if "pan_be_vat_return_id" in vals and not self.env.su:
            raise UserError(self.env._("Use the buttons of the return."))

    def write(self, vals):
        """The closing entry of a return goes back with the return"""
        self._check_be_vat_return(vals)
        if vals.get("state") in ("draft", "cancel"):
            vat_return = (
                self.env["pan.l10n.be.vat.return"]
                .sudo()
                .search([("closing_move_id", "in", self.ids)], limit=1)
            )
            if vat_return:
                raise UserError(
                    self.env._(
                        "This is the closing entry of VAT return %s. Set that return to "
                        "draft instead.",
                        vat_return.name,
                    )
                )
        return super().write(vals)


class LockException(models.Model):
    _inherit = "account.lock_exception"

    pan_be_vat_return_id = fields.Many2one(
        "pan.l10n.be.vat.return",
        string="Corrected Belgian VAT Return",
        readonly=True,
        index="btree_not_null",
        ondelete="cascade",
    )
