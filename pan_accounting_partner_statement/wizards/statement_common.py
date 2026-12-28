# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import Command, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import SQL, format_date

REPORTS = {
    "outstanding.statement.wizard": "partner_statement.outstanding_statement",
    "activity.statement.wizard": "partner_statement.activity_statement",
    "detailed.activity.statement.wizard": (
        "partner_statement.detailed_activity_statement"
    ),
}


class StatementCommon(models.AbstractModel):
    _inherit = "statement.common.wizard"

    partner_ids = fields.Many2many(
        "res.partner",
        string="Contacts",
        default=lambda self: self._default_partner_ids(),
    )
    partner_count = fields.Integer(compute="_compute_partner_count")
    is_sent = fields.Boolean(readonly=True)

    def _default_partner_ids(self):
        """The invoices of a contact person are on the company"""
        context = self.env.context
        if context.get("active_model", "res.partner") != "res.partner":
            return self.env["res.partner"]
        partners = self.env["res.partner"].browse(context.get("active_ids", []))
        return partners.commercial_partner_id

    @api.depends("partner_ids")
    def _compute_partner_count(self):
        for wizard in self:
            wizard.partner_count = len(wizard.partner_ids)

    def _pan_partners(self):
        """The chosen ones, else everybody with something open"""
        self.ensure_one()
        partners = self.partner_ids.commercial_partner_id
        if partners:
            return partners
        # Rights and record rules of the user go for this search
        found = self.env["account.move.line"]._read_group(
            [
                ("company_id", "child_of", self.company_id.id),
                ("parent_state", "=", "posted"),
                ("account_type", "=", self.account_type),
                ("partner_id", "!=", False),
                ("date", "<=", self.date_end),
                "|",
                ("reconciled", "=", False),
                ("full_reconcile_id.reconciled_line_ids.date", ">", self.date_end),
            ],
            ["partner_id"],
        )
        partners = self.env["res.partner"].union(*(row[0] for row in found))
        partners = partners.commercial_partner_id
        if not partners:
            raise UserError(self.env._("Nothing is open."))
        return partners.sorted("complete_name")

    def _prepare_statement(self):
        # In an own "self": the partners of OCA come from the context
        chosen = self.with_context(active_ids=self._pan_partners().ids)
        return super(StatementCommon, chosen)._prepare_statement()

    # --- Email --------------------------------------------------------------------------

    def _pan_with_content(self):
        """({partners with something on the statement}, the choices)"""
        data = self._prepare_statement()
        report = self.env[f"report.{REPORTS[self._name]}"]
        # It takes the ones without items out of the list it is given
        values = report._get_report_values(
            list(data["partner_ids"]),
            {**data, "partner_ids": list(data["partner_ids"])},
        )
        kept = [
            partner
            for partner in values["doc_ids"]
            if any(
                currency["lines"] or currency["balance_forward"]
                for currency in values["data"][partner]["currencies"].values()
            )
        ]
        return self.env["res.partner"].browse(kept), data

    def _pan_attachment(self, partner, data):
        name = REPORTS[self._name]
        content, _kind = (
            self.env["ir.actions.report"]
            .with_context(lang=partner.lang or self.env.lang)
            ._render_qweb_pdf(
                name, partner.ids, data={**data, "partner_ids": partner.ids}
            )
        )
        title = self.with_context(lang=partner.lang or self.env.lang).env._("Statement")
        # As from the composer: posting links it to the contact. Who invoices may not
        # change contacts, so may not put a file on one either.
        return self.env["ir.attachment"].create(
            {
                "name": f"{title} {partner.name} {self.date_end}.pdf",
                "raw": content,
                "mimetype": "application/pdf",
                "res_model": "mail.compose.message",
                "res_id": 0,
            }
        )

    def _pan_template(self):
        template = self.env.ref(
            "pan_accounting_partner_statement.mail_template_statement",
            raise_if_not_found=False,
        )
        if not template:
            raise UserError(self.env._("The email template of the statement is gone."))
        return template

    def _pan_mail_context(self, partner):
        return {
            "pan_statement": True,
            "pan_company": self.company_id.name,
            "pan_date": format_date(self.env, self.date_end, lang_code=partner.lang),
        }

    def _pan_check_send(self):
        self.ensure_one()
        if not self.env.user.has_group("account.group_account_invoice"):
            raise AccessError(self.env._("Only who invoices can send a statement."))
        if self.account_type != "asset_receivable":
            raise UserError(self.env._("Only a statement to a customer can be sent."))

    def action_ask_send(self):
        """More than one: say how many customers get an email"""
        self._pan_check_send()
        partners, _data = self._pan_with_content()
        if not partners:
            raise UserError(self.env._("Nothing is open."))
        without = partners.filtered(lambda p: not self._pan_to(p).email)
        ask = self.env["pan.statement.send"].create(
            {
                "wizard_model": self._name,
                "wizard_id": self.id,
                "customer_count": len(partners - without),
                "without_email": ", ".join(without.mapped("display_name")),
            }
        )
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Send Statements"),
            "res_model": ask._name,
            "res_id": ask.id,
            "view_mode": "form",
            "views": [[False, "form"]],
            "target": "new",
        }

    def _pan_to(self, partner):
        return partner.browse(partner.address_get(["invoice"])["invoice"])

    def action_send(self):
        """One contact: the email to look at first. More: an email for each."""
        self._pan_check_send()
        partners, data = self._pan_with_content()
        if not partners:
            raise UserError(self.env._("Nothing is open."))
        template = self._pan_template()
        if len(self._pan_partners()) == 1:
            attachment = self._pan_attachment(partners, data)
            to = self._pan_to(partners)
            return {
                "type": "ir.actions.act_window",
                "name": self.env._("Send"),
                "res_model": "mail.compose.message",
                "view_mode": "form",
                "views": [[False, "form"]],
                "target": "new",
                "context": {
                    **self._pan_mail_context(partners),
                    "default_composition_mode": "comment",
                    "default_model": "res.partner",
                    "default_res_ids": partners.ids,
                    "default_template_id": template.id,
                    "default_partner_ids": to.ids,
                    "default_attachment_ids": [Command.set(attachment.ids)],
                },
            }
        # A second click waits here, and then finds that it was done
        self.flush_recordset()
        self.env.cr.execute(
            SQL(
                "SELECT is_sent FROM %s WHERE id = %s FOR UPDATE",
                SQL.identifier(self._table),
                self.id,
            )
        )
        if self.env.cr.fetchone()[0]:
            raise UserError(self.env._("These statements are sent already."))
        without = partners.browse()
        for partner in partners:
            to = self._pan_to(partner)
            if not to.email:
                without += partner
                continue
            mail = template.with_context(**self._pan_mail_context(partner))
            partner.with_context(pan_statement=True).message_post(
                subject=mail._render_field("subject", partner.ids, compute_lang=True)[
                    partner.id
                ],
                body=mail._render_field("body_html", partner.ids, compute_lang=True)[
                    partner.id
                ],
                partner_ids=to.ids,
                attachment_ids=self._pan_attachment(partner, data).ids,
                message_type="comment",
                subtype_xmlid="mail.mt_comment",
                email_layout_xmlid="mail.mail_notification_light",
            )
        self.is_sent = True
        sent = len(partners) - len(without)
        message = self.env._("Statements sent: %s.", sent)
        if without:
            message += " " + self.env._(
                "No email address: %s.", ", ".join(without.mapped("display_name"))
            )
        return {
            "type": "ir.actions.client",
            "tag": "display_notification",
            "params": {
                "message": message,
                "type": "warning" if without else "success",
                "sticky": bool(without),
                "next": {"type": "ir.actions.act_window_close"},
            },
        }
