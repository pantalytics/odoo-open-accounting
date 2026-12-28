# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""A reminder counts when its email went out or its letter was printed, and the customer
gets it once."""

import smtplib
from unittest.mock import patch

from dateutil.relativedelta import relativedelta

from odoo import Command, fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import new_test_user, tagged
from odoo.tools import mute_logger

from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.addons.base.tests.common import MockSmtplibCase

REFUSED = smtplib.SMTPRecipientsRefused({"customer@example.com": (550, b"No mailbox")})


@tagged("post_install", "-at_install")
class TestReminderMail(MockSmtplibCase, AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        cls.company._pan_set_follow_up()
        cls.company.email = "books@example.com"
        cls.partner_a.email = "customer@example.com"
        cls.levels = cls.company.credit_policy_id.level_ids.sorted("level")
        cls.levels.channel = "email"
        cls.today = fields.Date.context_today(cls.company)
        cls.bookkeeper = cls.make_user("pan_reminder", "account.group_account_user")
        cls.env = cls.env(
            user=cls.bookkeeper, context={"allowed_company_ids": cls.company.ids}
        )
        cls.invoice = cls.book(100.0)

    @classmethod
    def make_user(cls, login, group, **vals):
        return new_test_user(
            cls.env(su=True),
            login=login,
            groups=f"base.group_user,{group}",
            email=f"{login}@example.com",
            company_id=cls.company.id,
            company_ids=[Command.set(cls.company.ids)],
            **vals,
        )

    @classmethod
    def book(cls, amount, partner=None):
        day = cls.today - relativedelta(days=15)
        invoice = cls.env["account.move"].create(
            {
                "move_type": "out_invoice",
                "partner_id": (partner or cls.partner_a).id,
                "invoice_date": day,
                "invoice_payment_term_id": False,
                "invoice_date_due": day,
                "invoice_line_ids": [
                    Command.create(
                        {"name": "Work", "price_unit": amount, "tax_ids": []}
                    )
                ],
            }
        )
        invoice.action_post()
        return invoice

    def run_at(self, months=0):
        run = self.env["credit.control.run"].create(
            {"date": self.today + relativedelta(months=months)}
        )
        run.generate_credit_lines()
        return run

    def approve(self, months=0):
        run = self.run_at(months)
        run.set_to_ready_lines()
        run.run_channel_action()
        return run

    def queue(self):
        return (
            self.env["mail.mail"]
            .sudo()
            .search([("model", "=", "credit.control.communication")])
        )

    def deliver(self, error=None, connect=None, mails=None):
        """What the job of the mail queue does; returns the addresses that got mail"""
        with (
            self.mock_smtplib_connection(),
            mute_logger("odoo.addons.mail.models.mail_mail"),
        ):
            session = type(self.testing_smtp_session)
            send = session.send_message

            def send_message(this, message, smtp_from, smtp_to_list):
                if error:
                    raise error
                return send(this, message, smtp_from, smtp_to_list)

            server = type(self.env["ir.mail_server"])
            connection = patch.object(server, "_connect__", side_effect=connect)
            with patch.object(session, "send_message", send_message):
                if connect:
                    connection.start()
                try:
                    (mails or self.queue()).send()
                finally:
                    if connect:
                        connection.stop()
        self.env.invalidate_all()
        return [address for mail in self.emails for address in mail["smtp_to_list"]]

    def counted(self):
        """The levels the customer was reminded of, straight from the table"""
        self.env.flush_all()
        self.env.cr.execute(
            "SELECT level FROM credit_control_line WHERE invoice_id = %s AND state = "
            "'sent' ORDER BY id",
            [self.invoice.id],
        )
        return [row[0] for row in self.env.cr.fetchall()]

    def test_send_before_approving(self):
        run = self.run_at()
        with self.assertRaisesRegex(UserError, "Approve the reminders first"):
            run.run_channel_action()
        run.set_to_ready_lines()
        run.run_channel_action()
        self.assertEqual(run.line_ids.state, "queued")
        with self.assertRaisesRegex(UserError, "nothing to send"):
            run.run_channel_action()

    def test_lists_without_a_filter(self):
        """OCA's list opens on what is still to send: what failed is not on it"""
        run = self.approve()
        for action in (run.open_failed_lines(), run.open_credit_lines()):
            self.assertNotIn("search_default", str(action["context"]))

    def test_sent(self):
        run = self.approve()
        self.assertEqual(run.line_ids.state, "queued")
        self.assertEqual(run.line_ids.communication_id.send_state, "queued")
        # while it is in the queue it is not counted, and not made again
        self.assertFalse(self.run_at(1).line_ids)
        self.assertEqual(self.deliver(), ["customer@example.com"])
        self.assertEqual(run.line_ids.state, "sent")
        self.assertEqual(run.line_ids.communication_id.send_state, "sent")
        self.assertFalse(run.failed_count)
        self.assertEqual(self.deliver(), [], "the queue runs again")
        self.approve(2)
        self.deliver()
        self.assertEqual(self.counted(), [1, 2])
        with self.assertRaisesRegex(UserError, "no failed reminder"):
            run.action_send_again()

    def failed(self, run, failure, detail=""):
        line = run.line_ids
        self.assertEqual(line.state, "email_error")
        self.assertEqual(line.send_failure, failure)
        self.assertIn(detail, line.send_failure_detail or "")
        self.assertEqual(run.failed_count, 1)
        reminder = line.communication_id
        self.assertEqual(reminder.send_state, "failed")
        self.assertEqual(reminder.send_failure, failure)
        self.assertEqual(run.open_failed_lines()["domain"], [("id", "in", line.ids)])
        # no second level, and not the first again
        later = self.run_at(2)
        self.assertFalse(later.line_ids)
        self.assertIn("last reminder was not sent yet", later.report)
        self.assertIn(": 1.", later.report)
        self.assertEqual(self.counted(), [])

    def again(self, run):
        run.action_send_again()
        self.assertEqual(run.line_ids.state, "queued")
        self.assertFalse(run.line_ids.send_failure)
        self.assertEqual(self.deliver(), ["customer@example.com"])
        self.assertEqual(self.deliver(), [])
        self.assertEqual(self.counted(), [1])
        self.assertEqual(len(run.line_ids.communication_id), 1)
        later = self.approve(3)
        self.assertEqual(later.line_ids.level, 2)
        self.assertNotIn("not sent yet", later.report)
        self.deliver()
        self.assertEqual(self.counted(), [1, 2])

    def test_refused_by_the_mail_server(self):
        run = self.approve()
        self.assertEqual(self.deliver(REFUSED), [])
        self.failed(run, "unknown", "550")
        self.again(run)

    def test_no_connection(self):
        run = self.approve()
        self.deliver(connect=ConnectionRefusedError("Connection refused"))
        self.failed(run, "mail_smtp", "Connection refused")
        self.again(run)

    def test_no_address(self):
        run = self.run_at()
        run.set_to_ready_lines()
        self.partner_a.sudo().email = False
        run.run_channel_action()
        self.deliver()
        self.failed(run, "mail_email_missing")
        self.partner_a.sudo().email = "customer@example.com"
        self.again(run)

    def test_cancelled(self):
        run = self.approve()
        self.queue().cancel()
        self.failed(run, "cancelled")
        self.again(run)

    def test_deleted(self):
        run = self.approve()
        self.queue().unlink()
        self.failed(run, "deleted")
        self.again(run)

    def test_message_deleted(self):
        """The database takes the email along, and tells nobody"""
        run = self.approve()
        self.queue().mail_message_id.sudo().unlink()
        self.env.invalidate_all()
        self.assertEqual(run.line_ids.state, "queued")
        self.run_at(1)
        self.failed(run, "deleted")
        self.again(run)

    def test_bounce(self):
        """It went out, and came back a day later"""
        run = self.approve()
        message = self.queue().mail_message_id
        self.deliver()
        self.assertEqual(run.line_ids.state, "sent")
        message.notification_ids.sudo().write(
            {
                "notification_status": "bounce",
                "failure_type": "mail_bounce",
                "failure_reason": "Mailbox\n full",
            }
        )
        self.failed(run, "mail_bounce", "Mailbox full")
        # the message of the second one is deleted before it goes out
        run.action_send_again()
        self.queue().filtered(
            lambda mail: mail.state == "outgoing"
        ).mail_message_id.sudo().unlink()
        self.env.invalidate_all()
        self.run_at(2)
        self.failed(run, "deleted")
        self.again(run)

    def test_bounce_after_the_next_one(self):
        """What was counted stays"""
        self.approve()
        message = self.queue().mail_message_id
        self.deliver()
        self.approve(2)
        self.deliver()
        message.notification_ids.sudo().write({"notification_status": "bounce"})
        self.assertEqual(self.counted(), [1, 2])

    def test_sent_again_from_the_queue(self):
        """The administrator does it with Odoo's own button, on the email"""
        run = self.approve()
        self.deliver(REFUSED)
        mail = self.queue()
        mail.action_retry()
        self.assertEqual(run.line_ids.state, "queued")
        with self.assertRaises(UserError):
            run.action_send_again()
        self.assertEqual(self.deliver(), ["customer@example.com"])
        self.assertEqual(self.counted(), [1])

    def test_only_one_email_is_left(self):
        run = self.approve()
        self.deliver(REFUSED)
        first = self.queue()
        run.action_send_again()
        self.assertFalse(first.exists())
        self.assertEqual(len(self.queue()), 1)
        with self.assertRaises(UserError):
            run.line_ids.communication_id.action_send_again()
        self.assertEqual(len(self.queue()), 1)

    def test_printed_instead(self):
        """Then the email that waits stays home, also when it is tried again"""
        run = self.approve()
        self.deliver(REFUSED)
        mail = self.queue()
        self.env["credit.control.printer"].create(
            {"line_ids": run.line_ids.ids}
        ).print_lines()
        self.assertEqual(run.line_ids.state, "sent")
        self.assertFalse(run.line_ids.send_failure)
        mail.mark_outgoing()
        self.assertEqual(self.deliver(), [])
        self.assertEqual(mail.state, "cancel")
        self.assertEqual(self.counted(), [1])

    def test_marked_by_hand(self):
        run = self.approve()

        def marker(name):
            return self.env["credit.control.marker"].create(
                {"name": name, "line_ids": run.line_ids.ids}
            )

        with self.assertRaises(UserError):  # it is about to go out
            marker("to_be_sent").mark_lines()
        self.deliver(REFUSED)
        marker("sent").mark_lines()
        self.assertEqual(self.counted(), [1])
        self.assertFalse(run.failed_count)
        with self.assertRaises(UserError):
            run.action_send_again()

    def test_paid_before_it_is_sent_again(self):
        run = self.approve()
        self.deliver(REFUSED)
        self.env["account.payment.register"].with_context(
            active_model="account.move", active_ids=self.invoice.ids
        ).create({})._create_payments()
        run.action_send_again()
        self.assertEqual(run.line_ids.state, "ignored")
        self.assertEqual(self.deliver(), [])

    def test_one_of_two_paid_before_it_is_sent_again(self):
        """The email asks for the other one only"""
        other = self.book(37.5)
        run = self.approve()
        self.assertEqual(len(run.line_ids.communication_id), 1)
        self.deliver(REFUSED)
        self.env["account.payment.register"].with_context(
            active_model="account.move", active_ids=self.invoice.ids
        ).create({})._create_payments()
        run.action_send_again()
        line = run.line_ids.filtered(lambda ln: ln.invoice_id == other)
        self.assertEqual(line.communication_id.total_due, 37.5)
        self.assertEqual(self.deliver(), ["customer@example.com"])
        self.assertEqual((run.line_ids - line).state, "ignored")
        self.assertEqual(line.state, "sent")

    def test_approved_and_never_sent(self):
        run = self.run_at()
        run.set_to_ready_lines()
        later = self.run_at(2)
        self.assertFalse(later.line_ids)
        self.assertIn(": 1.", later.report)
        run.run_channel_action()
        self.deliver()
        self.assertEqual(self.counted(), [1])

    def test_never_approved(self):
        self.run_at()
        self.assertEqual(self.run_at(2).line_ids.level, 1)

    def test_letter(self):
        self.levels.sudo().channel = "letter"
        run = self.approve()
        self.assertEqual(self.counted(), [1])
        self.assertFalse(self.queue())
        self.assertEqual(run.line_ids.communication_id.send_state, "sent")

    def test_copy_for_a_colleague(self):
        """Somebody follows the reminder: the email to them says nothing about the one
        to the customer."""
        colleague = self.make_user("pan_follower", "account.group_account_user")
        run = self.run_at()
        run.set_to_ready_lines()
        create = type(self.env["credit.control.communication"]).create

        def follow(this, vals_list):
            made = create(this, vals_list)
            made.message_subscribe(
                colleague.partner_id.ids,
                self.env.ref("account_credit_control.mt_request").ids,
            )
            return made

        with patch.object(
            type(self.env["credit.control.communication"]), "create", follow
        ):
            run.run_channel_action()
        mails = self.queue()
        self.assertEqual(len(mails), 2)
        copy = mails.filtered(lambda m: colleague.partner_id in m.recipient_ids)
        self.assertEqual(self.deliver(mails=copy), ["pan_follower@example.com"])
        self.assertEqual(run.line_ids.state, "queued")
        self.deliver(REFUSED, mails=mails - copy)
        self.failed(run, "unknown", "550")

    def test_reminder_from_before(self):
        """An upgrade changes none. The last one tells: a failed one that a later one came
        after is history."""
        first = self.approve()
        self.deliver()
        second = self.approve(2)
        self.deliver()
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE credit_control_line SET state = 'email_error' WHERE id = %s",
            first.line_ids.ids,
        )
        self.env.invalidate_all()
        self.assertEqual(second.line_ids.state, "sent")
        with self.assertRaises(UserError):
            first.action_send_again()
        self.assertEqual(self.run_at(4).line_ids.level, 3)

    def test_who_may(self):
        run = self.approve()
        self.deliver(REFUSED)
        for group in (
            "account.group_account_readonly",
            "account.group_account_invoice",
        ):
            user = self.make_user(f"pan_{group[-8:]}", group)
            with self.assertRaises(AccessError), self.env.cr.savepoint():
                run.with_user(user).action_send_again()
            with self.assertRaises(AccessError), self.env.cr.savepoint():
                run.line_ids.communication_id.with_user(user).action_send_again()

    def test_other_company(self):
        run = self.approve()
        self.deliver(REFUSED)
        other = self.env["res.company"].sudo().create({"name": "Second"})
        user = self.make_user("pan_second_reminder", "account.group_account_user")
        user.sudo().write(
            {"company_ids": [Command.set(other.ids)], "company_id": other.id}
        )
        with self.assertRaises(AccessError):
            run.with_user(user).with_context(
                allowed_company_ids=other.ids
            ).action_send_again()
