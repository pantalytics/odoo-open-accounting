# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, fields, models
from odoo.exceptions import UserError

from . import grids


class VatReturnLine(models.Model):
    _name = "pan.l10n.be.vat.return.line"
    _description = "Belgian VAT Return Line"
    _order = "sequence, id"

    return_id = fields.Many2one(
        "pan.l10n.be.vat.return", required=True, ondelete="cascade", index=True
    )
    company_id = fields.Many2one(related="return_id.company_id")
    currency_id = fields.Many2one(related="return_id.currency_id")
    state = fields.Selection(related="return_id.state")
    sequence = fields.Integer(readonly=True)
    # A line without a grid is the title of a frame.
    grid = fields.Char(readonly=True)
    name = fields.Char(string="Description", compute="_compute_name")
    amount_books = fields.Monetary(string="Entries", readonly=True)
    amount_before = fields.Monetary(string="Previous Return", readonly=True)
    amount = fields.Monetary(readonly=True)
    amount_carried = fields.Monetary(string="Next Return", readonly=True)
    has_entries = fields.Boolean(compute="_compute_has_entries")

    @api.depends("grid", "sequence")
    @api.depends_context("lang")
    def _compute_name(self):
        for line in self:
            if line.grid in grids.GRIDS:
                name = grids.GRIDS[line.grid].name
            elif line.grid:
                name = grids.TO_PAY if line.grid == "71" else grids.TO_RECEIVE
            elif line.sequence // 100 < len(grids.FRAMES):
                name = grids.FRAMES[line.sequence // 100][0]
            else:
                name = grids.BALANCE
            line.name = name._translate(self.env.lang or "en_US")

    @api.depends("grid")
    def _compute_has_entries(self):
        for line in self:
            line.has_entries = line.grid in grids.GRIDS

    @api.model_create_multi
    def create(self, vals_list):
        self._check_computed()
        return super().create(vals_list)

    def write(self, vals):
        self._check_computed()
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_computed(self):
        self._check_computed()

    def _check_computed(self):
        """The figures come from the entries, and those of a closed return stay"""
        if not self.env.su:
            raise UserError(self.env._("The amounts come from the journal entries."))

    def action_open_entries(self):
        self.ensure_one()
        items = self.return_id._items(grids.GRIDS[self.grid].tags)
        return {
            "type": "ir.actions.act_window",
            "name": f"{self.grid} {self.name}",
            "res_model": "account.move.line",
            "views": [
                [self.env.ref("account.view_move_line_tax_audit_tree").id, "list"],
                [False, "form"],
            ],
            "domain": [("id", "in", items.ids)],
            "context": {"create": False},
        }
