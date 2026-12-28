# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, fields, models
from odoo.exceptions import UserError

from .. import rules


class PanOssReturnPart(models.AbstractModel):
    _name = "pan.oss.return.part"
    _description = "Part of an OSS Return"

    return_id = fields.Many2one(
        "pan.oss.return", required=True, index=True, ondelete="cascade", readonly=True
    )
    company_id = fields.Many2one(related="return_id.company_id", store=True, index=True)
    euro_id = fields.Many2one(related="return_id.euro_id")

    def _pan_check_draft(self):
        filed = self.return_id.filtered(lambda r: r.state != "draft")
        if filed and not self.env.context.get("pan_oss_undo"):
            raise UserError(
                self.env._("%s is filed and does not change any more.", filed[0].name)
            )

    @api.model_create_multi
    def create(self, vals_list):
        records = super().create(vals_list)
        records._pan_check_draft()
        return records

    def write(self, vals):
        self._pan_check_draft()
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_filed(self):
        self._pan_check_draft()


class PanOssReturnLine(models.Model):
    _name = "pan.oss.return.line"
    _description = "OSS Return Line"
    _inherit = "pan.oss.return.part"
    _order = "return_id, part desc, quarter desc, id"
    _rec_name = "country_id"

    part = fields.Selection(
        [("supply", "Supplies"), ("correction", "Corrections")],
        required=True,
        readonly=True,
    )
    quarter = fields.Date(
        string="First Day of the Quarter", required=True, readonly=True
    )
    quarter_name = fields.Char(string="Quarter", compute="_compute_quarter_name")
    country_id = fields.Many2one("res.country", required=True, readonly=True)
    supply = fields.Selection([("goods", "Goods"), ("services", "Services")])
    dispatch_country_id = fields.Many2one("res.country", string="Dispatched From")
    dispatch_vat = fields.Char(
        string="VAT Number There", compute="_compute_dispatch_vat"
    )
    rate = fields.Float(string="VAT %", digits=(16, 2), aggregator=None)
    rate_type = fields.Selection([("standard", "Standard"), ("reduced", "Reduced")])
    base = fields.Monetary(string="Taxable Amount", currency_field="euro_id")
    vat = fields.Monetary(string="VAT", currency_field="euro_id")
    move_ids = fields.Many2many(
        "account.move", "pan_oss_return_line_move_rel", "line_id", "move_id"
    )
    # What the VAT is made of: {currency: amount} and, in the currency of the company,
    # {account: amount}. A later correction is what these say less than the books.
    source = fields.Json()
    booked = fields.Json()

    @api.depends("quarter")
    def _compute_quarter_name(self):
        for line in self:
            line.quarter_name = line.quarter and rules.quarter_name(line.quarter)

    @api.depends("dispatch_country_id", "return_id.home_country_id")
    def _compute_dispatch_vat(self):
        """[GUIDE] part 2d: the VAT number in the member state the goods come from, or the
        code of that state for who has none"""
        for line in self:
            country = line.dispatch_country_id
            if line.supply != "goods" or country == line.return_id.home_country_id:
                line.dispatch_vat = False
                continue
            position = (
                self.env["account.fiscal.position"]
                .sudo()
                .search(
                    [
                        ("company_id", "parent_of", line.company_id.id),
                        ("country_id", "=", country.id),
                        ("foreign_vat", "!=", False),
                    ],
                    limit=1,
                )
            )
            line.dispatch_vat = position.foreign_vat or rules.country_code(
                country.code or ""
            )

    def action_view_moves(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": f"{self.country_id.name} {self.quarter_name}",
            "res_model": "account.move",
            "view_mode": "list,form",
            "views": [
                (self.env.ref("account.view_move_tree").id, "list"),
                (False, "form"),
            ],
            "domain": [("id", "in", self.move_ids.ids)],
            "context": {"create": False},
        }


class PanOssReturnCountry(models.Model):
    _name = "pan.oss.return.country"
    _description = "OSS Return per Country"
    _inherit = "pan.oss.return.part"
    _order = "return_id, id"
    _rec_name = "country_id"

    country_id = fields.Many2one("res.country", required=True, readonly=True)
    supply_vat = fields.Monetary(string="Supplies", currency_field="euro_id")
    correction_vat = fields.Monetary(string="Corrections", currency_field="euro_id")
    balance = fields.Monetary(currency_field="euro_id")


class PanOssReturnRate(models.Model):
    _name = "pan.oss.return.rate"
    _description = "OSS Exchange Rate"
    _inherit = "pan.oss.return.part"
    _order = "return_id, day desc, id"
    _rec_name = "currency_id"

    currency_id = fields.Many2one("res.currency", required=True)
    day = fields.Date(string="Last Day of the Quarter", required=True)
    rate = fields.Float(string="Units for One Euro", digits=(16, 6))
    published = fields.Date(string="Published On")

    _once = models.UniqueIndex("(return_id, currency_id, day)")

    def write(self, vals):
        result = super().write(vals)
        if "rate" in vals and not self.env.context.get("pan_oss_updating"):
            self.return_id._pan_update()
        return result
