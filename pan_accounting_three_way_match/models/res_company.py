# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import fields, models

from .account_move import NOTHING_LEFT


class ResCompany(models.Model):
    _inherit = "res.company"

    pan_three_way_match = fields.Boolean("3-Way Matching")
    pan_match_tolerance_percent = fields.Float(
        "Price Tolerance (%)",
        help="How far the price on a bill may be from the price on the order. With an "
        "amount filled in too, both limits count. Without either, no difference passes.",
    )
    pan_match_tolerance_amount = fields.Monetary(
        "Price Tolerance (Amount)",
        help="How far the amount of a bill line may be from what was ordered. With a "
        "percentage filled in too, both limits count.",
    )

    _pan_match_tolerance = models.Constraint(
        "CHECK(pan_match_tolerance_percent >= 0 AND pan_match_tolerance_amount >= 0)",
        "A price tolerance cannot be negative.",
    )

    def write(self, vals):
        settings = (
            "pan_three_way_match",
            "pan_match_tolerance_percent",
            "pan_match_tolerance_amount",
        )
        changed = self.filtered(
            lambda company: any(
                name in vals and company[name] != vals[name] for name in settings
            )
        )
        result = super().write(vals)
        changed._pan_match_again()
        return result

    def _pan_match_again(self):
        """The setting changed: ask again of every bill that is still to be paid. What was
        paid before the setting was switched on is left alone."""
        Move = self.env["account.move"].sudo()
        mine = [("company_id", "in", self.ids), ("move_type", "=", "in_invoice")]
        bills = Move.search(
            [
                *mine,
                ("state", "!=", "cancel"),
                ("payment_state", "not in", (*NOTHING_LEFT, "invoicing_legacy")),
                "|",
                ("invoice_line_ids.purchase_line_id", "!=", False),
                ("pan_should_be_paid_manual", "!=", False),
            ]
        ) | Move.search([*mine, ("pan_should_be_paid", "!=", False)])
        self.env.add_to_compute(Move._fields["pan_should_be_paid"], bills)
