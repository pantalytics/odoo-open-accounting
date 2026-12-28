# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import fields, models


class PanClosingTemplate(models.Model):
    _name = "pan.closing.template"
    _description = "Closing Check"
    _order = "sequence, id"

    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=1000)
    active = fields.Boolean(default=True)
    code = fields.Char(readonly=True, copy=False)
    is_automatic = fields.Boolean(string="Automatic", compute="_compute_is_automatic")
    for_month = fields.Boolean(string="Month", default=True)
    for_quarter = fields.Boolean(string="Quarter", default=True)
    for_year = fields.Boolean(string="Year", default=True)
    company_id = fields.Many2one("res.company", string="Company")

    _code_once = models.UniqueIndex("(code) WHERE code IS NOT NULL")

    def _compute_is_automatic(self):
        for template in self:
            template.is_automatic = bool(template.code)
