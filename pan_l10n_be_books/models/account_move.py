# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import fields, models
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

    def write(self, vals):
        """The closing entry of a return goes back with the return"""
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
