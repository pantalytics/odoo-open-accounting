# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

import math

from odoo import api, fields, models
from odoo.exceptions import UserError


def whole(quantity):
    """In whole units, half up; something is never nothing"""
    if not quantity:
        return 0
    rounded = math.floor(abs(round(quantity, 6)) + 0.5) or 1
    return rounded if quantity > 0 else -rounded


class IntrastatProductComputationLine(models.Model):
    _inherit = "intrastat.product.computation.line"

    pan_manual = fields.Boolean(string="By Hand", readonly=True)
    pan_statistical_value = fields.Monetary(
        string="Statistical Value",
        currency_field="company_currency_id",
        help="The value with the delivery costs that are on the invoice.",
    )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get("invoice_line_id"):
                vals["pan_manual"] = True
                vals.setdefault(
                    "pan_statistical_value",
                    vals.get("amount_company_currency", 0)
                    + vals.get("amount_accessory_cost_company_currency", 0),
                )
        lines = super().create(vals_list)
        lines.parent_id._pan_check_draft()
        return lines

    def write(self, vals):
        if set(vals) != {"declaration_line_id"}:
            self.parent_id._pan_check_draft()
        return super().write(vals)

    def unlink(self):
        """What was added by hand stays when the lines are made again"""
        self.parent_id._pan_check_draft()
        lines = self
        if self.env.context.get("pan_keep_manual"):
            lines = self.filtered(lambda line: not line.pan_manual)
        return super(IntrastatProductComputationLine, lines).unlink()

    @api.constrains("vat")
    def _check_vat(self):
        """The check list names a wrong number; an error here would stop all lines"""

    def _group_line_hashcode_fields(self):
        return {
            **super()._group_line_hashcode_fields(),
            "incoterm": self.incoterm_id.id or False,
        }

    def _prepare_grouped_fields(self, fields_to_sum):
        return {
            **super()._prepare_grouped_fields(fields_to_sum),
            "incoterm_id": self.incoterm_id.id,
        }

    def _fields_to_sum(self):
        return [*super()._fields_to_sum(), "pan_statistical_value"]

    def _prepare_declaration_line(self, line_number):
        """The OCA cuts 2.7 pieces to 2: the field is a whole number"""
        vals = super()._prepare_declaration_line(line_number)
        vals["suppl_unit_qty"] = whole(sum(self.mapped("suppl_unit_qty")))
        return vals


class IntrastatProductDeclarationLine(models.Model):
    _inherit = "intrastat.product.declaration.line"

    pan_statistical_value = fields.Monetary(
        string="Statistical Value", currency_field="company_currency_id"
    )

    def write(self, vals):
        if "done" in self.parent_id.mapped("state"):
            raise UserError(self.env._("This declaration is done. Make a correction."))
        return super().write(vals)

    def unlink(self):
        if not self.env.context.get(
            "pan_back_to_draft"
        ) and "done" in self.parent_id.mapped("state"):
            raise UserError(self.env._("This declaration is done. Make a correction."))
        return super().unlink()
