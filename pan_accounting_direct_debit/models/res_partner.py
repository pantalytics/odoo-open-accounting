# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, models


class ResPartner(models.Model):
    _inherit = "res.partner"

    @api.depends(
        "commercial_partner_id.bank_ids.mandate_ids.state",
        "commercial_partner_id.bank_ids.mandate_ids.last_debit_date",
        "commercial_partner_id.bank_ids.mandate_ids.pan_end_date",
    )
    @api.depends_context("company")
    def _compute_valid_mandate_id(self):
        """OCA takes the first one it meets, also one that has ended"""
        found = {}
        for mandate in self.env["account.banking.mandate"].search(
            [
                ("partner_id", "in", self.commercial_partner_id.ids),
                ("company_id", "=", self.env.company.id),
                ("state", "in", ("valid", "final")),
            ]
        ):
            if mandate._pan_refused():
                continue
            found.setdefault(mandate.partner_id, []).append(mandate)
        for partner in self:
            mandates = found.get(partner.commercial_partner_id, [])
            partner.valid_mandate_id = min(
                mandates,
                key=lambda m: (m.type != "recurrent", m.state != "valid", -m.id),
                default=False,
            )
