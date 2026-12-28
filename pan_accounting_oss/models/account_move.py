# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, fields, models
from odoo.exceptions import UserError


class AccountMove(models.Model):
    _inherit = "account.move"

    pan_oss_date = fields.Date(
        string="OSS Supply Date",
        copy=False,
        help="The quarter of the One Stop Shop return, when that is not the one of the "
        "invoice date. On a credit note: the date of the supply it corrects. It is known "
        "already when the credit note was made from the invoice.",
    )
    pan_has_oss = fields.Boolean(compute="_compute_pan_has_oss")
    pan_oss_return_id = fields.One2many(
        "pan.oss.return",
        "move_id",
        string="OSS Return",
        readonly=True,
        groups="account.group_account_readonly",
    )

    @api.depends("line_ids.tax_ids")
    def _compute_pan_has_oss(self):
        for move in self:
            move.pan_has_oss = any(move.line_ids.tax_ids.mapped("pan_is_oss"))

    def _pan_check_oss_filed(self):
        """A return that was filed is not filed again: a change goes on the next one, by a
        credit note."""
        if self.env.context.get("pan_oss_undo") or not self.ids:
            return
        filed = [("return_id.state", "=", "filed"), ("move_ids", "in", self.ids)]
        line = self.env["pan.oss.return.line"].sudo().search(filed, limit=1)
        if line:
            raise UserError(
                self.env._(
                    "%(move)s is on %(return)s, which is filed. Make a credit note.",
                    move=(line.move_ids & self.sudo())[0].display_name,
                    **{"return": line.return_id.name},
                )
            )
        if self.sudo().pan_oss_return_id:
            raise UserError(
                self.env._(
                    "%(move)s is the entry of %(return)s. Set that back to draft.",
                    move=self.sudo().pan_oss_return_id[0].move_id.display_name,
                    **{"return": self.sudo().pan_oss_return_id[0].name},
                )
            )

    def button_draft(self):
        self._pan_check_oss_filed()
        return super().button_draft()

    def button_cancel(self):
        self._pan_check_oss_filed()
        return super().button_cancel()

    def _reverse_moves(self, default_values_list=None, cancel=False):
        if not self.env.context.get("pan_oss_undo") and self.sudo().pan_oss_return_id:
            self._pan_check_oss_filed()
        return super()._reverse_moves(default_values_list, cancel)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_on_oss_return(self):
        self._pan_check_oss_filed()


class AccountMoveLine(models.Model):
    _inherit = "account.move.line"

    def _pan_oss_shipping(self):
        """The ids of the delivery costs: they go with the goods"""
        Order = self.env.get("sale.order.line")
        if Order is None or "is_delivery" not in Order._fields:
            return set()
        return set(
            self.filtered(
                lambda item: any(item.sale_line_ids.mapped("is_delivery"))
            ).ids
        )

    def _pan_oss_origins(self, home):
        """{id: country} of the goods that came from a warehouse in another country. Without
        Inventory, or for goods on no order, nobody can tell: they come from home."""
        if "sale_line_ids" not in self._fields or "stock.warehouse" not in self.env:
            return {}
        warehouses = self.env["stock.warehouse"].sudo().with_context(active_test=False)
        abroad = warehouses.search(
            [
                ("company_id", "in", self.company_id.ids),
                ("partner_id.country_id", "not in", [False, home.id]),
            ]
        )
        if not abroad or "move_ids" not in self.env["sale.order.line"]._fields:
            return {}
        origins = {}
        for line in self:
            moves = line.sale_line_ids.move_ids.filtered(
                lambda m: m.state == "done" and m.location_dest_id.usage == "customer"
            )
            warehouse = (
                moves.picking_type_id.warehouse_id
                or line.sale_line_ids.order_id.warehouse_id
            )[:1]
            if warehouse in abroad:
                origins[line.id] = warehouse.partner_id.country_id.id
        return origins
