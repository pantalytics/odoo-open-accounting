# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from markupsafe import Markup

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools import format_date

from odoo.addons.pan_accounting.locking import wait_for


class PanAssetChange(models.Model):
    _name = "pan.asset.change"
    _description = "Asset Change"
    _order = "date desc, id desc"
    _rec_name = "asset_id"
    _check_company_auto = True

    asset_id = fields.Many2one(
        "account.asset", required=True, readonly=True, ondelete="cascade", index=True
    )
    company_id = fields.Many2one(related="asset_id.company_id", store=True, index=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    change_type = fields.Selection(
        [("pause", "Pause"), ("resume", "Resume"), ("reevaluate", "Re-evaluate")],
        string="Change",
        required=True,
        readonly=True,
    )
    state = fields.Selection(
        [("done", "Done"), ("undone", "Undone")],
        string="Status",
        default="done",
        required=True,
        readonly=True,
    )
    date = fields.Date(required=True, readonly=True)
    date_resume = fields.Date("Resume From", readonly=True)
    value_before = fields.Monetary("Book Value Before", readonly=True)
    value_after = fields.Monetary("Book Value After", readonly=True)
    salvage_before = fields.Monetary("Salvage Value Before", readonly=True)
    salvage_after = fields.Monetary("Salvage Value After", readonly=True)
    end_before = fields.Date("Ending Date Before", readonly=True)
    end_after = fields.Date("Ending Date After", readonly=True)
    note = fields.Text(readonly=True)
    move_id = fields.Many2one(
        "account.move",
        "Journal Entry",
        readonly=True,
        check_company=True,
        index="btree_not_null",
    )
    increase_asset_id = fields.Many2one(
        "account.asset", "Value Increase", readonly=True, index="btree_not_null"
    )
    # Of the asset that this one is an increase of
    parent_id = fields.Many2one("pan.asset.change", readonly=True, ondelete="cascade")
    child_ids = fields.One2many("pan.asset.change", "parent_id", readonly=True)
    # The asset as it was, to go back to
    before = fields.Json(readonly=True)
    can_undo = fields.Boolean(compute="_compute_can_undo")

    @api.depends("state", "parent_id", "asset_id.pan_change_ids.state")
    def _compute_can_undo(self):
        for change in self:
            change.can_undo = (
                change.state == "done"
                and not change.parent_id
                and change.asset_id._pan_last_change() == change
            )

    def action_open_entry(self):
        self.ensure_one()
        return self.move_id._get_records_action()

    def action_undo(self):
        for change in self:
            asset = change.asset_id
            asset.check_access("write")
            wait_for(asset._pan_family())
            change.invalidate_recordset()
            if change.state == "undone":
                continue
            if change.parent_id:
                raise UserError(
                    self.env._(
                        "This change was made on %s. Undo it there.",
                        change.parent_id.asset_id.display_name,
                    )
                )
            change._undo()
            asset.message_post(
                body=self.env._(
                    "Undone: %(change)s from %(date)s",
                    change=change._label(),
                    date=format_date(self.env, change.date),
                )
            )
        return True

    def _label(self):
        labels = dict(self._fields["change_type"]._description_selection(self.env))
        return labels[self.change_type]

    def _pan_message(self):
        """What changed, for the chatter of the asset"""
        self.ensure_one()
        currency = self.currency_id
        rows = [(self.env._("From"), format_date(self.env, self.date))]
        if self.date_resume:
            rows.append(
                (self.env._("Resume From"), format_date(self.env, self.date_resume))
            )
        for label, before, after, show in (
            (
                self.env._("Book Value"),
                self.value_before,
                self.value_after,
                currency.format,
            ),
            (
                self.env._("Salvage Value"),
                self.salvage_before,
                self.salvage_after,
                currency.format,
            ),
            (
                self.env._("Ending Date"),
                self.end_before,
                self.end_after,
                lambda day: format_date(self.env, day),
            ),
        ):
            if after and before != after:
                rows.append((label, f"{show(before)} → {show(after)}"))
        if self.move_id:
            rows.append((self.env._("Journal Entry"), self.move_id._get_html_link()))
        if self.increase_asset_id:
            rows.append(
                (self.env._("Value Increase"), self.increase_asset_id._get_html_link())
            )
        if self.note:
            rows.append((self.env._("Note"), self.note))
        items = Markup().join(
            Markup("<li>%s: %s</li>") % (label, value) for label, value in rows
        )
        return Markup("<b>%s</b><ul>%s</ul>") % (self._label(), items)

    def _undo(self):
        self.ensure_one()
        asset = self.asset_id
        if asset._pan_last_change() != self:
            raise UserError(
                self.env._(
                    "%s was changed again after this. Undo that first.",
                    asset.display_name,
                )
            )
        if asset.state not in ("open", "close"):
            raise UserError(
                self.env._("%s is not running anymore.", asset.display_name)
            )
        asset._pan_check_open_day(self.date)
        increase = self.increase_asset_id
        depreciated = asset._pan_regular_lines().filtered(
            lambda line: (
                line._pan_is_posted()
                and (line.pan_date_from or line.line_date) >= self.date
            )
        ) | increase.depreciation_line_ids.filtered(
            lambda line: line.type != "create" and line._pan_is_posted()
        )
        if depreciated:
            raise UserError(
                self.env._(
                    "Depreciation of %(asset)s is posted from %(date)s on. Take that "
                    "back first.",
                    asset=depreciated[0].asset_id.display_name,
                    date=format_date(self.env, self.date),
                )
            )
        if increase._pan_last_change():
            raise UserError(
                self.env._(
                    "%s was changed again after this. Undo that first.",
                    increase.display_name,
                )
            )
        for child in self.sudo().child_ids.filtered(lambda c: c.state == "done"):
            child._undo()
        move = self.move_id
        self.sudo().state = "undone"
        lines = asset.depreciation_line_ids.filtered(
            lambda line: line.pan_change_id == self
        ).with_context(unlink_from_asset=True)
        for line in lines:
            line.write({"move_id": False})
        lines.unlink()
        if increase:
            increase.depreciation_line_ids.with_context(
                allow_asset_line_update=True
            ).filtered(lambda line: line.type != "create").unlink()
            increase.state = "draft"
            increase.unlink()
        move.with_context(
            pan_asset_change_undo=True, allow_asset=True, unlink_from_asset=True
        )._pan_take_back(self.company_id)
        # The user may change the asset, but not the fields that are of the changes
        asset.sudo().write(self.before["vals"])
        asset._pan_remake(asset._pan_load(self.before["rows"]))
