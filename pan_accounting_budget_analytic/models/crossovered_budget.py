# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

import json
import re
from urllib.parse import quote

from lxml import etree

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError

OPEN_STATES = ("confirm", "validate")
# What the amounts of an open budget hang on.
FROZEN = {"date_from", "date_to", "budget_type", "company_id"}


class CrossoveredBudget(models.Model):
    _inherit = "crossovered.budget"
    _check_company_auto = True
    _order = "date_from desc, name, id desc"

    # Budgets that were made without a type have costs as negative amounts: that is Both.
    budget_type = fields.Selection(
        selection=[("revenue", "Revenue"), ("expense", "Expense"), ("both", "Both")],
        default="both",
        required=True,
        tracking=True,
        help="Both: revenue is positive, costs are negative.",
    )
    state = fields.Selection(
        selection_add=[("confirm", "Open"), ("revised", "Revised"), ("validate",)],
        ondelete={"revised": "set done"},
    )
    pan_revised_id = fields.Many2one(
        "crossovered.budget",
        string="Revision of",
        readonly=True,
        copy=False,
        index="btree_not_null",
        ondelete="set null",
        check_company=True,
    )
    pan_revision_ids = fields.One2many("crossovered.budget", "pan_revised_id")
    pan_revision = fields.Integer(string="Revision", readonly=True, copy=False)
    pan_version_count = fields.Integer(compute="_compute_pan_versions")
    pan_can_draft = fields.Boolean(compute="_compute_pan_versions")

    @api.depends("state", "pan_revised_id", "pan_revision_ids.state")
    def _compute_pan_versions(self):
        for budget in self:
            budget.pan_version_count = len(budget._pan_versions())
            budget.pan_can_draft = budget.state in (
                *OPEN_STATES,
                "cancel",
                "done",
            ) or (
                budget.state == "revised"
                and all(rev.state == "cancel" for rev in budget.pan_revision_ids)
            )

    def _pan_versions(self):
        self.ensure_one()
        first = self._origin
        while first.pan_revised_id:
            first = first.pan_revised_id
        versions = last = first
        while last := last.pan_revision_ids:
            versions += last
        return versions

    def copy_data(self, default=None):
        vals_list = super().copy_data(default)
        if "name" not in (default or {}):
            for budget, vals in zip(self, vals_list):
                vals["name"] = self.env._("%s (copy)", budget.name)
        return vals_list

    @api.constrains("date_from", "date_to")
    def _pan_check_dates(self):
        for budget in self:
            if budget.date_from > budget.date_to:
                raise ValidationError(
                    self.env._(
                        "The start date of %s is after its end date.", budget.name
                    )
                )

    @api.model_create_multi
    def create(self, vals_list):
        # An import may bring a budget that is open, with its lines.
        budgets = super(
            CrossoveredBudget, self.with_context(pan_new_budget=True)
        ).create(vals_list)
        return self.browse(budgets.ids)

    def write(self, vals):
        fixed = FROZEN & vals.keys()
        for budget in self if fixed else ():
            if budget.state != "draft" and any(
                budget._fields[name].convert_to_cache(vals[name], budget)
                != budget._fields[name].convert_to_cache(budget[name], budget)
                for name in fixed
            ):
                raise UserError(self._pan_not_draft())
        moved = {}
        for name in ("date_from", "date_to"):
            if name in vals:
                for budget in self:
                    moved[budget, name] = budget.crossovered_budget_line_ids.filtered(
                        lambda line, b=budget, n=name: line[n] == b[n]
                    )
        res = super().write(vals)
        # Lines have the period of their budget, unless they were given another.
        for (budget, name), lines in moved.items():
            lines = lines.exists().filtered(
                lambda line, b=budget, n=name: line[n] != b[n]
            )
            if lines:
                lines.write({name: budget[name]})
        return res

    def _pan_check_draft(self):
        if any(budget.state != "draft" for budget in self):
            raise UserError(self._pan_not_draft())

    def _pan_not_draft(self):
        return self.env._(
            "Only a budget in draft can be changed. Reset it to draft, or revise it."
        )

    @api.ondelete(at_uninstall=False)
    def _pan_unlink_draft_or_cancelled(self):
        if any(budget.state not in ("draft", "cancel") for budget in self):
            raise UserError(
                self.env._("Only a budget in draft or a cancelled one can be deleted.")
            )

    @api.onchange("date_from", "date_to")
    def _onchange_pan_period(self):
        for name in ("date_from", "date_to"):
            for line in self.crossovered_budget_line_ids:
                own = line._origin and line._origin[name] != self._origin[name]
                if self[name] and not own:
                    line[name] = self[name]

    def action_budget_confirm(self):
        for budget in self:
            if budget.date_from > budget.date_to:
                raise UserError(
                    self.env._("%s: the start date is after the end date.", budget.name)
                )
        super().action_budget_confirm()
        for budget in self.filtered("pan_revised_id"):
            name = re.sub(r" Rev \d+$", "", budget.name)
            budget.name = f"{name} Rev {budget.pan_revision}"
            if budget.pan_revised_id.state != "cancel":
                budget.pan_revised_id.state = "revised"

    def action_budget_draft(self):
        self.invalidate_recordset(["pan_can_draft"])
        for budget in self:
            if budget.state != "draft" and not budget.pan_can_draft:
                raise UserError(
                    self.env._(
                        "%s has a newer version. Cancel that one first.", budget.name
                    )
                )
        super().action_budget_draft()

    def action_pan_revise(self):
        self.ensure_one()
        # Two people at once make one revision.
        self.env.cr.execute(
            "UPDATE crossovered_budget SET write_date = write_date WHERE id = %s",
            [self.id],
        )
        self.invalidate_recordset()
        revision = self.pan_revision_ids.filtered(lambda b: b.state != "cancel")[:1]
        if not revision:
            if self.state not in OPEN_STATES:
                raise UserError(self.env._("Only an open budget can be revised."))
            revision = self.copy(
                {
                    "name": self.name,
                    "pan_revised_id": self.id,
                    "pan_revision": self.pan_revision + 1,
                }
            )
            self.message_post(
                body=self.env._("Revision made: %s", revision._get_html_link())
            )
        return {
            "type": "ir.actions.act_window",
            "res_model": self._name,
            "res_id": revision.id,
            "view_mode": "form",
        }

    def action_pan_versions(self):
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Versions"),
            "res_model": self._name,
            "view_mode": "list,form",
            "domain": [("id", "in", self._pan_versions().ids)],
            "context": {"create": False},
        }

    def action_pan_lines(self):
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Budget Lines"),
            "res_model": "crossovered.budget.lines",
            "view_mode": "list",
            "views": [
                (
                    self.env.ref(
                        "pan_accounting_budget_analytic.crossovered_budget_lines_view_list"
                    ).id,
                    "list",
                )
            ],
            "domain": [("crossovered_budget_id", "in", self.ids)],
            "context": {"create": False},
        }

    def action_pan_report(self):
        action = self.env["ir.actions.act_window"]._for_xml_id(
            "pan_accounting_budget_analytic.pan_budget_report_action"
        )
        action["domain"] = [("budget_id", "in", self.ids)]
        action["context"] = {}
        return action

    def action_budget_report_xlsx(self):
        """OCA's Export has the columns of the OCA: ours are on the screen."""
        line = "crossovered_budget_line_ids"
        model = self.env["crossovered.budget.lines"]
        names = [*model._get_plan_fnames(), "general_budget_id", "date_from", "date_to"]
        names += ["planned_amount", "committed_amount", "practical_amount"]
        names += ["theoretical_amount"]
        info = model.fields_get(names, ["string", "type"])
        columns = [("name", self.env._("Budget"), "char")] + [
            (f"{line}/{name}", info[name]["string"], info[name]["type"])
            for name in names
        ]
        data = {
            "import_compat": False,
            "context": {"lang": self.env.lang, "tz": self.env.user.tz},
            "domain": [],
            "fields": [
                {"name": name, "label": label, "type": ttype}
                for name, label, ttype in columns
            ],
            "groupby": [],
            "ids": self.ids,
            "model": self._name,
        }
        action = super().action_budget_report_xlsx()
        action["url"] = f"/web/export/xlsx?data={quote(json.dumps(data))}"
        return action

    @api.model
    def _get_view(self, view_id=None, view_type="form", **options):
        """A column for each analytic plan, in the list inside the form as well."""
        arch, view = super()._get_view(view_id, view_type, **options)
        if view_type == "form":
            lines = arch.find(".//field[@name='crossovered_budget_line_ids']")
            for sub in lines if lines is not None else ():
                if isinstance(sub.tag, str) and not isinstance(sub, etree._Comment):
                    self.env["crossovered.budget.lines"]._patch_view(sub, view, sub.tag)
        return arch, view
