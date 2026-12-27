# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""A reminder counts when its email went out or its letter was printed.

The OCA counts every reminder that was approved, so the next run made the second one for a
customer who never got the first. Here an email that failed, was cancelled or deleted, or
came back, leaves its lines in Emailing Error with the reason. The item stays at its level
until somebody sends it again, prints it, or marks it as done."""

from markupsafe import Markup

from odoo import api, fields, models
from odoo.exceptions import UserError

FAILED = ("error", "email_error")
UNSENT = ("to_be_sent", "queued", *FAILED)
FAILURES = [
    ("unknown", "Unknown error"),
    ("mail_bounce", "Email came back (bounce)"),
    ("mail_spam", "Detected as spam"),
    ("mail_email_invalid", "Invalid email address"),
    ("mail_email_missing", "No email address"),
    ("mail_from_invalid", "Invalid sender address"),
    ("mail_from_missing", "No sender address"),
    ("mail_smtp", "No connection with the mail server"),
    ("mail_bl", "Blacklisted address"),
    ("mail_optout", "Opted out"),
    ("mail_dup", "Duplicate email"),
    ("cancelled", "Email cancelled"),
    ("deleted", "Email deleted before it was sent"),
]


class CreditControlLine(models.Model):
    _inherit = "credit.control.line"

    send_failure = fields.Selection(FAILURES, "Not Sent", readonly=True, copy=False)
    send_failure_detail = fields.Char("Failure Reason", readonly=True, copy=False)

    def write(self, values):
        if values.get("state", "email_error") not in FAILED:
            values = {**values, "send_failure": False, "send_failure_detail": False}
        return super().write(values)

    def _pan_failed(self, failure, detail=False):
        """The email of these did not reach the customer"""
        if failure not in dict(FAILURES):
            failure, detail = "unknown", detail or failure
        self.write(
            {
                "state": "email_error",
                "send_failure": failure,
                "send_failure_detail": (detail or "").strip()[:500],
            }
        )

    def _pan_last(self):
        """The ones that no later reminder of the same item came after"""
        last = {}
        for line in self.search(
            [
                ("move_line_id", "in", self.move_line_id.ids),
                ("state", "not in", ("draft", "ignored")),
                ("manually_overridden", "=", False),
            ],
            order="id",
        ):
            last[line.move_line_id] = line
        return self.filtered(lambda line: last.get(line.move_line_id) == line)

    def _pan_check_mails(self):
        """An email can be gone without a word, as when its message is deleted"""
        for communication in self.filtered(
            lambda line: line.state == "queued"
        ).communication_id:
            mails = communication._pan_mails()
            if "outgoing" in mails.mapped("state"):
                continue
            lines = communication.credit_control_line_ids.filtered(
                lambda line: line.state == "queued"
            )
            last = mails.filtered(
                lambda mail: (
                    "bounce" not in mail.notification_ids.mapped("notification_status")
                )
            ).sorted("id")[-1:]
            if last.state == "sent":
                lines.write({"state": "sent"})
            elif last.state == "cancel":
                lines._pan_failed("cancelled")
            elif last:
                lines._pan_failed(last.failure_type or "unknown", last.failure_reason)
            else:
                lines._pan_failed("deleted")

    def _pan_send_again(self):
        """Once, also when two people do it: the second waits for the first, and then
        finds nothing that failed."""
        lines = self.filtered(lambda line: line.channel == "email")
        lines = lines.try_lock_for_update()
        lines.invalidate_recordset(["state"])
        lines = lines.filtered(lambda line: line.state in FAILED)._pan_last()
        if not lines:
            raise UserError(self.env._("There is no failed reminder to send again."))
        lines.write({"state": "to_be_sent"})
        lines = lines._pan_drop_settled()
        old = lines.communication_id
        again = old.filtered(lambda comm: comm.credit_control_line_ids <= lines)
        rest = lines - again.credit_control_line_ids
        # Nobody may send the first email after all
        old._pan_mails().filtered(lambda mail: mail.state != "sent").unlink()
        again._onchange_partner_id()
        new = again._generate_comm_from_credit_lines(rest)
        (again | new)._generate_emails()
        return lines


class CreditControlCommunication(models.Model):
    _inherit = "credit.control.communication"

    send_state = fields.Selection(
        [
            ("open", "Not Sent"),
            ("queued", "Queued"),
            ("sent", "Sent"),
            ("failed", "Failed"),
        ],
        "Status",
        compute="_compute_send_state",
    )
    send_failure = fields.Selection(FAILURES, "Failure", compute="_compute_send_state")
    send_failure_detail = fields.Char("Failure Reason", compute="_compute_send_state")

    @api.depends(
        "credit_control_line_ids.state",
        "credit_control_line_ids.send_failure",
        "credit_control_line_ids.send_failure_detail",
    )
    def _compute_send_state(self):
        for communication in self:
            lines = communication.credit_control_line_ids
            states = set(lines.mapped("state"))
            failed = lines.filtered(lambda line: line.state in FAILED)[:1]
            communication.send_failure = failed.send_failure
            communication.send_failure_detail = failed.send_failure_detail
            communication.send_state = (
                "failed"
                if failed
                else "queued"
                if "queued" in states
                else "sent"
                if "sent" in states
                else "open"
            )

    def _pan_mails(self):
        """The emails that bring these to the customer"""
        mails = self.env["mail.mail"].sudo()
        return mails.search(
            [("model", "=", self._name), ("res_id", "in", self.ids)]
        ).filtered(lambda mail: mail._pan_reminder())

    def _send_communications_by_email(self):
        result = super()._send_communications_by_email()
        for communication in self:
            if not communication._pan_mails():
                communication.credit_control_line_ids.filtered(
                    lambda line: line.state == "queued"
                )._pan_failed("mail_email_missing")
        return result

    def action_send_again(self):
        self.credit_control_line_ids._pan_send_again()


class CreditControlRun(models.Model):
    _inherit = "credit.control.run"

    failed_count = fields.Integer("Failed Reminders", compute="_compute_failed_count")

    @api.depends("line_ids.state")
    def _compute_failed_count(self):
        for run in self:
            run.failed_count = len(run.line_ids.filtered(lambda ln: ln.state in FAILED))

    def action_send_again(self):
        self.line_ids._pan_send_again()

    def open_credit_lines(self):
        """OCA's list filters on what is still to send, also after sending"""
        action = super().open_credit_lines()
        action["context"] = {"create": False}
        return action

    def open_failed_lines(self):
        action = self.open_credit_lines()
        failed = self.line_ids.filtered(lambda line: line.state in FAILED)
        action["domain"] = [("id", "in", failed.ids)]
        return action

    def _generate_credit_lines(self):
        self.env["credit.control.line"].search(
            [("state", "=", "queued"), ("company_id", "=", self.company_id.id)]
        )._pan_check_mails()
        policies = self.policy_ids.filtered(lambda policy: not policy.do_nothing)
        unsent = self.env["account.move.line"].union(
            *(policy._pan_unsent(self) for policy in policies)
        )
        lines = super()._generate_credit_lines()
        if unsent:
            self.report = (self.report or Markup()) + Markup("<p>%s</p>") % self.env._(
                "Overdue invoices passed over, because their last reminder was not sent "
                "yet or its email failed: %s.",
                len(unsent.move_id),
            )
        return lines


class CreditControlPolicy(models.Model):
    _inherit = "credit.control.policy"

    def _move_lines_domain(self, credit_control_run):
        return [
            *super()._move_lines_domain(credit_control_run),
            ("id", "not in", self._pan_unsent(credit_control_run).ids),
        ]

    def _pan_unsent(self, run):
        """Overdue items with a reminder that has yet to go out: not one level up, and not
        a second time the same."""
        lines = self.env["credit.control.line"].search(
            [
                ("state", "in", UNSENT),
                ("manually_overridden", "=", False),
                ("company_id", "=", run.company_id.id),
                ("move_line_id.reconciled", "=", False),
            ]
        )
        return lines._pan_last().move_line_id.filtered_domain(
            self._pan_items_domain(run)
        )


class CreditControlMarker(models.TransientModel):
    _inherit = "credit.control.marker"

    @api.model
    def _filter_lines(self, lines):
        """An email in the queue goes out, whatever its line says"""
        lines = super()._filter_lines(lines)
        queued = lines.filtered(lambda line: line.state == "queued")
        waiting = (
            queued.communication_id._pan_mails()
            .filtered(lambda mail: mail.state == "outgoing")
            .mapped("res_id")
        )
        return lines.filtered(
            lambda line: (
                line.state != "queued" or line.communication_id.id not in waiting
            )
        )


class MailMessage(models.Model):
    _inherit = "mail.message"

    def _pan_reminder(self, partners, address):
        """The reminder that this brings to these people, if they are the customer. A
        copy for a colleague who follows it says nothing about the customer."""
        reminder = self.env["credit.control.communication"].sudo()
        if self.model != reminder._name or self.subtype_id != self.env.ref(
            "account_credit_control.mt_request", raise_if_not_found=False
        ):
            return reminder
        if not (address or partners & self.partner_ids):
            return reminder
        return reminder.browse(self.res_id).exists()


class MailMail(models.Model):
    _inherit = "mail.mail"

    def _pan_reminder(self):
        self.ensure_one()
        mail = self.sudo()
        return mail.mail_message_id._pan_reminder(mail.recipient_ids, mail.email_to)

    def _update_control_line_status(self):
        """In place of the OCA's, that knows no reason, takes a colleague's copy for the
        customer's, and leaves an email that is sent later in error."""
        reached = self.env.context.get("pan_reached")
        for mail in self:
            if not (reminder := mail._pan_reminder()):
                continue
            sudo = mail.sudo()
            lines = reminder.credit_control_line_ids
            queued = lines.filtered(lambda line: line.state == "queued")
            if sudo.state == "sent" and reached is None:
                queued.write({"state": "sent"})
            elif sudo.state == "sent" and (
                sudo.email_to
                or (sudo.recipient_ids & sudo.mail_message_id.partner_ids).filtered(
                    lambda partner: partner.id in reached
                )
            ):
                lines.filtered(
                    lambda line: line.state in ("queued", "email_error")
                ).write({"state": "sent"})
            elif sudo.state == "cancel":
                queued._pan_failed("cancelled")
            elif sudo.state != "outgoing":
                failure = (
                    sudo.failure_type
                    or self.env.context.get("pan_failure")
                    or "unknown"
                )
                if failure == "mail_email_invalid" and not (
                    sudo.email_to or any(sudo.recipient_ids.mapped("email"))
                ):
                    failure = "mail_email_missing"
                queued._pan_failed(failure, sudo.failure_reason)

    def _postprocess_sent_message(
        self, success_pids, success_emails, failure_reason=False, failure_type=None
    ):
        self = self.with_context(
            pan_reached=[partner.id for partner in success_pids],
            pan_failure=failure_type,
        )
        return super()._postprocess_sent_message(
            success_pids=success_pids,
            success_emails=success_emails,
            failure_reason=failure_reason,
            failure_type=failure_type,
        )

    def _send(self, *args, **kwargs):
        """Out once: not when the reminder was sent again, printed or marked as done"""
        for mail in self:
            if (
                mail.state == "outgoing"
                and (reminder := mail._pan_reminder())
                and "queued" not in reminder.credit_control_line_ids.mapped("state")
            ):
                mail.cancel()
        return super()._send(*args, **kwargs)

    def write(self, vals):
        result = super().write(vals)
        if vals.get("state") == "cancel":
            self._update_control_line_status()
        elif vals.get("state") == "outgoing":
            for mail in self:
                if reminder := mail._pan_reminder():
                    reminder.credit_control_line_ids.filtered(
                        lambda line: line.state == "email_error"
                    )._pan_last().write({"state": "queued"})
        return result

    def unlink(self):
        lines = self.env["credit.control.line"].sudo()
        for mail in self:
            if mail.state != "sent" and (reminder := mail._pan_reminder()):
                lines |= reminder.credit_control_line_ids
        result = super().unlink()
        lines.filtered(lambda line: line.state == "queued")._pan_failed("deleted")
        return result


class MailNotification(models.Model):
    _inherit = "mail.notification"

    def write(self, vals):
        result = super().write(vals)
        if vals.get("notification_status") == "bounce":
            for notification in self.sudo():
                notification.mail_message_id._pan_reminder(
                    notification.res_partner_id, notification.mail_email_address
                ).credit_control_line_ids.filtered(
                    lambda line: line.state == "sent"
                )._pan_last()._pan_failed(
                    "mail_bounce", " ".join((vals.get("failure_reason") or "").split())
                )
        return result
