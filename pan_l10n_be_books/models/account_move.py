# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import fields, models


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
