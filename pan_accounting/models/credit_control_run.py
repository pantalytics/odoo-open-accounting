# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from markupsafe import Markup

from odoo import api, fields, models
from odoo.exceptions import UserError


class CreditControlRun(models.Model):
    _inherit = "credit.control.run"

    date = fields.Date(string="Date", default=fields.Date.context_today)

    @api.model
    def _default_policies(self):
        """Only policies that can find something: the ones with accounts."""
        return self.env["credit.control.policy"].search(
            [
                ("account_ids", "!=", False),
                ("do_nothing", "=", False),
                ("company_id", "in", (False, self.env.company.id)),
            ]
        )

    def run_channel_action(self):
        """Between approving and sending a customer can have paid."""
        states = self.line_ids.mapped("state")
        if "to_be_sent" not in states:
            raise UserError(
                self.env._("Approve the reminders first.")
                if "draft" in states
                else self.env._("There is nothing to send.")
            )
        self.line_ids._pan_drop_settled()
        if "to_be_sent" not in self.line_ids.mapped("state"):
            return {
                "type": "ir.actions.client",
                "tag": "display_notification",
                "params": {
                    "message": self.env._("These are paid. There is nothing to send."),
                    "type": "warning",
                    "next": {"type": "ir.actions.client", "tag": "soft_reload"},
                },
            }
        return super().run_channel_action()

    def _generate_credit_lines(self):
        """Say what was passed over: a payment can be registered and never arrive."""
        lines = super()._generate_credit_lines()
        policies = self.policy_ids.filtered(lambda policy: not policy.do_nothing)
        waiting = self.env["account.move.line"].union(
            *(policy._pan_paid_soon(self) for policy in policies)
        )
        if waiting:
            self.report = (self.report or Markup()) + Markup("<p>%s</p>") % self.env._(
                "Overdue invoices passed over, because a payment is registered for them "
                "that is not matched with the bank yet: %s.",
                len(waiting.move_id),
            )
        return lines


class CreditControlPolicy(models.Model):
    _inherit = "credit.control.policy"

    # OCA makes three policies with an English name, on the customer and in the settings
    name = fields.Char(translate=True)

    def _move_lines_domain(self, credit_control_run):
        """Nobody gets a reminder for an item with No Follow-Up on it, for a customer who is
        followed up by hand, or for an invoice with a payment on its way."""
        return [
            *self._pan_items_domain(credit_control_run),
            ("id", "not in", self._pan_paid_soon(credit_control_run).ids),
        ]

    def _pan_items_domain(self, run):
        return [
            *super()._move_lines_domain(run),
            ("no_followup", "=", False),
            ("partner_id.manual_followup", "=", False),
            ("partner_id.commercial_partner_id.manual_followup", "=", False),
        ]

    def _pan_paid_soon(self, run):
        """Overdue items that registered payments cover."""
        items = self.env["account.move.line"].search(
            [
                *self._pan_items_domain(run),
                ("debit", ">", 0),
                ("move_id.matched_payment_ids", "!=", False),
            ]
        )
        rest = items._pan_left_to_pay()
        return items.filtered(
            lambda item: rest[item] < run.company_id._pan_tolerance(item)
        )


class CreditControlLine(models.Model):
    _inherit = "credit.control.line"

    def _prepare_from_move_line(self, move_line, level, controlling_date, amount, vals):
        """Of an invoice with a payment on its way only the rest is due."""
        if move_line.move_id.sudo().matched_payment_ids:
            amount = move_line._pan_left_to_pay()[move_line]
        return super()._prepare_from_move_line(
            move_line, level, controlling_date, amount, vals
        )

    def _pan_drop_settled(self):
        """The lines still to send, with what is due today. The ones there is nothing to
        remind of are ignored."""
        waiting = self.filtered(lambda ln: ln.state == "to_be_sent")
        rest = waiting.move_line_id._pan_left_to_pay()
        settled = self.browse()
        for line in waiting:
            item = line.move_line_id
            due = rest[item]
            less = due < min(line.balance_due, line.company_id._pan_tolerance(item))
            if (
                due <= 0
                or less
                or item.reconciled
                or item.parent_state != "posted"
                or item.no_followup
                or line.partner_id.manual_followup
                or line.partner_id.commercial_partner_id.manual_followup
            ):
                settled |= line
            elif item.currency_id.compare_amounts(due, line.balance_due):
                line.balance_due = due
        settled.write({"state": "ignored"})
        return self - settled


class CreditControlEmailer(models.TransientModel):
    _inherit = "credit.control.emailer"

    def _send_emails(self):
        self.line_ids._pan_drop_settled()
        return super()._send_emails()


class CreditControlPrinter(models.TransientModel):
    _inherit = "credit.control.printer"

    def _get_lines(self, lines, predicate):
        return super()._get_lines(lines._pan_drop_settled(), predicate)
