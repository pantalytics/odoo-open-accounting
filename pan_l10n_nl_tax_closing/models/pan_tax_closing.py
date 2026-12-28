# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, fields, models
from odoo.fields import Domain


class PanTaxClosing(models.Model):
    _inherit = "pan.tax.closing"

    pan_nl_statement_id = fields.Many2one(
        "l10n.nl.vat.statement",
        string="VAT Return",
        readonly=True,
        copy=False,
        index="btree_not_null",
        ondelete="cascade",
        check_company=True,
    )

    def _pan_flow_fields(self):
        """With a return on it the closing does not look at its period any more"""
        return super()._pan_flow_fields() | {"pan_nl_statement_id"}

    def _pan_by_return(self):
        return super()._pan_by_return() or bool(self.sudo().pan_nl_statement_id)

    @api.model
    def _pan_by_hand(self):
        return super()._pan_by_hand() & Domain("pan_nl_statement_id", "=", False)

    def _pan_domain(self):
        """The return knows its entries: by invoice date, and with what was added from
        before the period"""
        if self.pan_nl_statement_id:
            return Domain("id", "in", self.pan_nl_statement_id._pan_vat_items().ids)
        return super()._pan_domain()

    def _pan_last_day(self, company):
        if self.pan_nl_statement_id:
            return self.pan_nl_statement_id._pan_last_day(company)
        return super()._pan_last_day(company)
