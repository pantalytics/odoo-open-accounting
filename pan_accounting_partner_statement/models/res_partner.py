# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import models


class ResPartner(models.Model):
    _inherit = "res.partner"

    def _mail_get_operation_for_mail_message_operation(self, message_operation):
        """Who invoices sends statements, also without the right to change contacts"""
        if (
            message_operation == "create"
            and self.env.context.get("pan_statement")
            and self.env.user.has_group("account.group_account_invoice")
        ):
            return dict.fromkeys(self, "read")
        return super()._mail_get_operation_for_mail_message_operation(message_operation)

    def _pan_open_wizard(self, xmlid):
        action = self.env["ir.actions.act_window"]._for_xml_id(xmlid)
        action["context"] = {
            **self.env.context,
            "active_model": "res.partner",
            "active_id": self[:1].id,
            "active_ids": self.ids,
            "default_receivable_accounts_only": True,
            "default_payable_accounts_only": True,
            "default_grouped_by": "partners",
        }
        return action

    def action_pan_ledger(self):
        return self._pan_open_wizard("pan_accounting_partner_statement.partner_ledger")

    def action_pan_statement(self):
        return self._pan_open_wizard("pan_accounting_partner_statement.outstanding")
