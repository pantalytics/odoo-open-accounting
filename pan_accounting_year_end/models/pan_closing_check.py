# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

import hashlib

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.tools import SQL
from odoo.tools.misc import formatLang

from odoo.addons.pan_accounting.models.flow_fields import defaults_given

DECISION = ("decision", "decided_by_id", "decided_on", "seen")
KEPT = ("kept_status", "kept_result", "kept_count", "kept_amount")
# What somebody may do with a check in the list
BY_HAND = ("note", "sequence", "name")


class PanClosingCheck(models.Model):
    _name = "pan.closing.check"
    _description = "Check of a Closing"
    _order = "sequence, id"

    closing_id = fields.Many2one(
        "pan.closing", required=True, index=True, ondelete="cascade", readonly=True
    )
    closing_state = fields.Selection(
        related="closing_id.state", string="Closing Status"
    )
    company_id = fields.Many2one(related="closing_id.company_id", store=True)
    currency_id = fields.Many2one(related="company_id.currency_id")
    template_id = fields.Many2one(
        "pan.closing.template", readonly=True, ondelete="set null"
    )
    code = fields.Char(readonly=True)
    name = fields.Char(required=True, translate=True)
    sequence = fields.Integer(default=1000)
    note = fields.Char()
    decision = fields.Selection(
        [("reviewed", "Reviewed"), ("anomaly", "Anomaly")], readonly=True
    )
    decided_by_id = fields.Many2one("res.users", string="By", readonly=True)
    decided_on = fields.Datetime(string="On", readonly=True)
    # What the check found when somebody looked at it: with something new it is open again
    seen = fields.Char(readonly=True)

    status = fields.Selection(
        [
            ("todo", "To Review"),
            ("passed", "Passed"),
            ("reviewed", "Reviewed"),
            ("anomaly", "Anomaly"),
        ],
        compute="_compute_result",
    )
    result = fields.Char(compute="_compute_result")
    item_count = fields.Integer(string="Items", compute="_compute_result")
    amount = fields.Monetary(compute="_compute_result")
    can_open = fields.Boolean(compute="_compute_result")

    kept_status = fields.Char(readonly=True)
    kept_result = fields.Char(readonly=True)
    kept_count = fields.Integer(readonly=True)
    kept_amount = fields.Float(readonly=True)

    _once = models.UniqueIndex(
        "(closing_id, template_id) WHERE template_id IS NOT NULL"
    )

    @api.depends("decision", "seen", "code", "closing_id.state", "kept_status")
    def _compute_result(self):
        """Now, as long as the period is open. After that: what it was at the closing."""
        for closing, checks in self.grouped("closing_id").items():
            closed = closing.state == "closed"
            family = closing._pan_family() if closing and not closed else None
            for check in checks:
                if closed:
                    check.status = check.kept_status or "todo"
                    check.result = check.kept_result
                    check.item_count = check.kept_count
                    check.amount = check.kept_amount
                    check.can_open = False
                    continue
                found = (
                    closing._pan_run(check.code, family) if check.code else None
                ) or {}
                check.item_count = found.get("count", 0)
                check.amount = found.get("amount", 0)
                check.result = found.get("text")
                check.can_open = bool(found.get("action") and found.get("count"))
                if check.decision == "anomaly":
                    check.status = "anomaly"
                elif check.code and not found.get("count"):
                    check.status = "passed"
                elif check.decision and check.seen == self._pan_key(found):
                    check.status = "reviewed"
                else:
                    check.status = "todo"

    @api.model
    def _pan_key(self, found):
        if not found:
            return "by hand"
        text = repr((found["count"], found.get("key"), f"{found.get('amount', 0):.2f}"))
        return hashlib.sha1(text.encode(), usedforsecurity=False).hexdigest()

    # --- Changes ----------------------------------------------------------------------

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.su:
            if set(defaults_given(self)) & {*DECISION, *KEPT, "code", "template_id"}:
                raise UserError(self.env._("Use the buttons of the check."))
            for vals in vals_list:
                if set(vals) - {*BY_HAND, "closing_id"}:
                    raise UserError(self.env._("Use the buttons of the check."))
        checks = super().create(vals_list)
        checks._pan_check_open()
        return checks

    def write(self, vals):
        if not self.env.su:
            allowed = set(BY_HAND)
            if set(vals) - allowed:
                raise UserError(self.env._("Use the buttons of the check."))
            if "name" in vals and any(check.template_id for check in self):
                raise UserError(
                    self.env._("The name of this check is in the configuration.")
                )
        self._pan_check_open()
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_closed(self):
        self._pan_check_open()
        if not self.env.su and any(check.template_id for check in self):
            raise UserError(
                self.env._("This check comes from the configuration. Archive it there.")
            )

    def _pan_check_open(self):
        if any(check.closing_id.state == "closed" for check in self):
            raise UserError(self.env._("A closed period does not change."))

    def _pan_decide(self, decision):
        self.closing_id._pan_need(
            "account.group_account_user", self.env._("Only a bookkeeper can do this.")
        )
        self.closing_id.check_access("write")
        for check in self:
            closing = check.closing_id
            # A closing that waits here for another one sees that the period is closed
            closing._pan_serialize()
            check._pan_check_open()
            if decision == "anomaly" and not check.note:
                raise UserError(self.env._("Write in the note what is wrong."))
            found = closing._pan_run(check.code) if check.code else None
            check.sudo().write(
                {
                    "decision": decision,
                    "decided_by_id": self.env.uid if decision else False,
                    "decided_on": fields.Datetime.now() if decision else False,
                    "seen": self._pan_key(found) if decision else False,
                }
            )
            words = {
                "reviewed": self.env._("Reviewed"),
                "anomaly": self.env._("Anomaly"),
                False: self.env._("To Review"),
            }
            closing.message_post(
                body=": ".join(filter(None, (check.name, words[decision], check.note)))
            )

    def action_reviewed(self):
        self._pan_decide("reviewed")

    def action_anomaly(self):
        self._pan_decide("anomaly")

    def action_reset(self):
        self._pan_decide(False)

    def _pan_keep(self):
        self.ensure_one()
        self.sudo().write(
            {
                "kept_status": self.status,
                "kept_result": self.result,
                "kept_count": self.item_count,
                "kept_amount": self.amount,
            }
        )

    def action_delete(self):
        """Only on a check that somebody added: the others are of the list"""
        self.unlink()

    def action_open_items(self):
        self.ensure_one()
        self.closing_id.check_access("read")
        found = self.closing_id._pan_run(self.code) if self.code else None
        if not found or not found.get("action"):
            raise UserError(self.env._("There is nothing to show."))
        family = self.closing_id._pan_family() & self.env.user.company_ids
        action = dict(found["action"])
        # The browser asks for the companies of the company menu, whatever an action says:
        # items of another one would be left out of the list without a word.
        Model = self.env.get(action.get("res_model"))
        if action.get("domain") and Model is not None and "company_id" in Model._fields:
            Model = Model.with_context(allowed_company_ids=family.ids)
            groups = Model._read_group(
                [*action["domain"], ("company_id", "in", family.ids)], ["company_id"]
            )
            hidden = self.env["res.company"].union(*(company for (company,) in groups))
            hidden -= self.env.companies
            if hidden:
                raise UserError(
                    self.env._(
                        "Select %s in the company menu too.",
                        ", ".join(hidden.mapped("name")),
                    )
                )
        action["context"] = {
            **action.get("context", {}),
            "allowed_company_ids": family.ids,
            "create": False,
        }
        return action


class PanClosing(models.Model):
    _inherit = "pan.closing"

    def _pan_money(self, amount):
        return formatLang(self.env, amount, currency_obj=self.company_id.currency_id)

    def _pan_found(self, ids, text="", amount=0, model="account.move", **more):
        """The answer of a check, with the records it is about"""
        ids = sorted(set(ids))
        action = {
            "type": "ir.actions.act_window",
            "name": more.pop("name", self.env._("Check")),
            "res_model": model,
            "view_mode": "list,form",
            "views": [[False, "list"], [False, "form"]],
            "domain": [("id", "in", ids)],
            **more,
        }
        return {
            "count": len(ids),
            "key": ids,
            "amount": amount,
            "text": text if ids else "",
            "action": action,
        }

    def _pan_sql(self, query, **values):
        self.env.cr.execute(SQL(query, **values))
        return self.env.cr.fetchall()
