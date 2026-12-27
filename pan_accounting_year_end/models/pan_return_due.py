# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import AccessError


class PanReturnFiled(models.Model):
    """That a return was filed, for one that is no record here: a listing"""

    _name = "pan.return.filed"
    _description = "Filed Return"

    company_id = fields.Many2one("res.company", required=True, index=True)
    code = fields.Char(required=True)
    date_to = fields.Date(required=True)

    _once = models.UniqueIndex("(company_id, code, date_to)")


class PanReturnDue(models.TransientModel):
    """One list of what is due. The returns themselves are records of their own apps."""

    _name = "pan.return.due"
    _description = "Tax Return Due"
    _order = "date_due, name, id"

    name = fields.Char(string="Return", readonly=True)
    company_id = fields.Many2one("res.company", readonly=True)
    date_from = fields.Date(string="From", readonly=True)
    date_to = fields.Date(string="To", readonly=True)
    date_due = fields.Date(string="Due Date", readonly=True)
    state = fields.Selection(
        [
            ("late", "Late"),
            ("open", "To File"),
            ("coming", "Upcoming"),
            ("done", "Filed"),
        ],
        string="Status",
        readonly=True,
    )
    res_model = fields.Char(readonly=True)
    res_id = fields.Many2oneReference(model_field="res_model", readonly=True)
    defaults = fields.Json(readonly=True)
    mark = fields.Char(readonly=True)

    @api.model
    def _pan_fill(self):
        """From a year ago to the periods that are running, of the selected companies"""
        if not self.env.user.has_group("account.group_account_readonly"):
            return self.browse()
        today = fields.Date.context_today(self)
        start = today + relativedelta(years=-1, day=1)
        rows = []
        for company in self.env.companies:
            company = company.with_context(pan_coming=True)
            for row in company._pan_returns(start, today + relativedelta(months=3)):
                state = self._pan_state(row["state"], row["date_to"], row["date_due"])
                record = row.get("record")
                rows.append(
                    {
                        "name": row["name"],
                        "company_id": company.id,
                        "date_from": row["date_from"],
                        "date_to": row["date_to"],
                        "date_due": row["date_due"],
                        "state": state,
                        "res_model": record._name if record else row.get("model"),
                        "res_id": record.id if record else False,
                        "defaults": row.get("context") or {},
                        "mark": row.get("mark"),
                    }
                )
        # The list of the last time: with a refresh of the page it would show up again
        self.sudo().search([("create_uid", "=", self.env.uid)]).unlink()
        return self.sudo().create(rows)

    @api.model
    def _pan_state(self, state, date_to, date_due):
        today = fields.Date.context_today(self)
        if state == "open" and date_to >= today:
            return "coming"
        if state == "open" and date_due and date_due < today:
            return "late"
        return state

    def action_filed(self):
        """Filed, or not after all"""
        if not self.env.user.has_group("account.group_account_user"):
            raise AccessError(self.env._("Only a bookkeeper can do this."))
        self.check_access("read")
        Filed = self.env["pan.return.filed"].sudo()
        for row in self.sudo().filtered("mark"):
            values = {
                "company_id": row.company_id.id,
                "code": row.mark,
                "date_to": row.date_to,
            }
            found = Filed.search([(key, "=", value) for key, value in values.items()])
            if row.state == "done":
                found.unlink()
                row.state = self._pan_state("open", row.date_to, row.date_due)
            else:
                if not found:
                    Filed.create(values)
                row.state = "done"

    @api.model
    def action_list(self):
        rows = self._pan_fill()
        action = self.env["ir.actions.act_window"]._for_xml_id(
            "pan_accounting_year_end.pan_return_due_window"
        )
        return {**action, "domain": [("id", "in", rows.ids)]}

    def action_refresh(self):
        """In place of the list that is there, not on top of it"""
        return {**self.action_list(), "target": "main"}

    def _pan_may_open(self):
        """Not every role that sees what is due may see, or make, the return itself"""
        Return = self.env[self.res_model]
        if self.res_id:
            return Return.browse(self.res_id).has_access("read")
        return Return.has_access("create")

    def action_open(self):
        self.ensure_one()
        if not self.res_model or not self._pan_may_open():
            return {
                "type": "ir.actions.act_window",
                "name": self.name,
                "res_model": self._name,
                "res_id": self.id,
                "view_mode": "form",
                "views": [[False, "form"]],
                "target": "new",
            }
        return {
            "type": "ir.actions.act_window",
            "res_model": self.res_model,
            "res_id": self.res_id,
            "view_mode": "form",
            "views": [[False, "form"]],
            "context": {
                **(self.defaults or {}),
                "allowed_company_ids": [
                    self.company_id.id,
                    *(self.env.companies - self.company_id).ids,
                ],
            },
        }
