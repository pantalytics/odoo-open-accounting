# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, fields, models


class PanClosingDialog(models.AbstractModel):
    """A dialog shows the name of its closing, also to who may not read it. So it is only
    for who may: the name says how far the other company got."""

    _name = "pan.closing.dialog"
    _description = "Close Period"

    closing_id = fields.Many2one("pan.closing", required=True, readonly=True)

    @api.model_create_multi
    def create(self, vals_list):
        dialogs = super().create(vals_list)
        dialogs.closing_id.check_access("read")
        return dialogs

    def write(self, vals):
        res = super().write(vals)
        if "closing_id" in vals:
            self.closing_id.check_access("read")
        return res


class PanClosingClose(models.TransientModel):
    _name = "pan.closing.close"
    _inherit = "pan.closing.dialog"
    _description = "Close Period"

    date_to = fields.Date(related="closing_id.date_to")
    check_ids = fields.Many2many("pan.closing.check", compute="_compute_check_ids")
    lock = fields.Boolean(
        string="Lock Journal Entries",
        compute="_compute_locks",
        store=True,
        readonly=False,
    )
    lock_tax = fields.Boolean(
        string="Lock Tax Return",
        compute="_compute_locks",
        store=True,
        readonly=False,
    )
    can_lock = fields.Boolean(compute="_compute_can_lock")
    can_lock_tax = fields.Boolean(compute="_compute_can_lock")

    @api.depends("closing_id")
    def _compute_can_lock(self):
        for wizard in self:
            company, day = wizard.closing_id.company_id, wizard.date_to
            wizard.can_lock = bool(day) and (
                (company.fiscalyear_lock_date or fields.Date.to_date("1900-01-01"))
                < day
            )
            wizard.can_lock_tax = bool(day) and (
                (company.tax_lock_date or fields.Date.to_date("1900-01-01")) < day
            )

    @api.depends("closing_id")
    def _compute_locks(self):
        for wizard in self:
            wizard.lock = wizard.can_lock
            wizard.lock_tax = wizard.can_lock_tax

    @api.depends("closing_id", "lock", "lock_tax")
    def _compute_check_ids(self):
        """What is open still, without the lock dates that this dialog sets"""
        for wizard in self:
            solved = {
                code
                for code, on in (
                    ("lock", wizard.lock),
                    ("tax_lock", wizard.lock_tax or wizard.lock),
                )
                if on
            }
            wizard.check_ids = wizard.closing_id.check_ids.filtered(
                lambda check, solved=solved: (
                    check.status in ("todo", "anomaly") and check.code not in solved
                )
            )

    def action_close(self):
        self.ensure_one()
        self.closing_id._pan_close(self.lock, self.lock_tax)
        return {"type": "ir.actions.act_window_close"}


class PanClosingReopen(models.TransientModel):
    _name = "pan.closing.reopen"
    _inherit = "pan.closing.dialog"
    _description = "Reopen Period"

    reason = fields.Char(required=True)

    def action_reopen(self):
        self.ensure_one()
        self.closing_id._pan_reopen(self.reason)
        return {"type": "ir.actions.act_window_close"}
