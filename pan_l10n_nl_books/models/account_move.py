# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import models
from odoo.exceptions import UserError


class AccountMove(models.Model):
    _inherit = "account.move"

    def _post(self, soft=True):
        """0% on a reverse charge or a sale within the EU needs the VAT number of the
        customer on the invoice (article 35a Wet OB). A credit note is always possible."""
        for move in self.filtered(
            lambda m: (
                m.move_type == "out_invoice"
                and m.company_id.root_id.chart_template == "nl"
                and not m.commercial_partner_id.vat
            )
        ):
            if taxes := move.invoice_line_ids.tax_ids.filtered("pan_needs_vat"):
                raise UserError(
                    self.env._(
                        "%(customer)s has no VAT number. %(tax)s needs one on the "
                        "invoice.",
                        customer=move.commercial_partner_id.display_name,
                        tax=", ".join(taxes.mapped("name")),
                    )
                )
        return super()._post(soft)
