# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""An exception to a lock date, for a person and a time, made on the Lock Dates screen. The
proof is an entry in the locked period: it is posted on its own day, or refused."""

from datetime import date, timedelta

from odoo import Command, fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, new_test_user, tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


@tagged("post_install", "-at_install")
class TestLockException(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        cls.boss = cls.make_user("pan_lock_boss", "account.group_account_manager")
        cls.one = cls.make_user("pan_lock_one", "account.group_account_user")
        cls.two = cls.make_user("pan_lock_two", "account.group_account_user")
        cls.company.sudo().write(
            {
                "fiscalyear_lock_date": date(2024, 6, 30),
                "hard_lock_date": date(2023, 12, 31),
            }
        )

    @classmethod
    def make_user(cls, login, group):
        return new_test_user(
            cls.env,
            login=login,
            groups=f"base.group_user,{group}",
            company_id=cls.company.id,
            company_ids=[Command.set(cls.company.ids)],
        )

    def screen(self, user=None):
        return (
            self.env["account.update.lock_date"]
            .with_user(user or self.boss)
            .with_company(self.company)
            .create({})
        )

    def add(self, user=None, **vals):
        action = self.screen(user).action_add_exception()
        form = Form(
            self.env[action["res_model"]]
            .with_user(user or self.boss)
            .with_context(allowed_company_ids=self.company.ids, **action["context"])
        )
        vals = {
            "lock_date_field": "fiscalyear_lock_date",
            "reason": "Correction for the accountant",
            **vals,
        }
        for name, value in vals.items():
            setattr(form, name, value)
        before = self.env["account.lock_exception"].search([])
        opened = form.save().action_add()
        self.assertEqual(opened["res_model"], "account.update.lock_date")
        self.env.invalidate_all()
        return self.env["account.lock_exception"].search([]) - before

    def day_posted(self, user, day, journal="default_journal_misc"):
        """The day in the ledger of an entry somebody posts, or None when it is refused or
        moved to the first open day"""
        self.env.invalidate_all()
        account = self.company_data["default_account_expense"].id
        try:
            with self.env.cr.savepoint():
                move = (
                    self.env["account.move"]
                    .with_user(user)
                    .with_company(self.company)
                    .create(
                        {
                            "date": day,
                            "journal_id": self.company_data[journal].id,
                            "line_ids": [
                                Command.create({"account_id": account, "balance": b})
                                for b in (10, -10)
                            ],
                        }
                    )
                )
                move.action_post()
                move.flush_recordset()
                self.env.cr.execute(
                    "SELECT date FROM account_move WHERE id = %s", move.ids
                )
                posted = self.env.cr.fetchone()[0]
                return posted if posted == day else None
        except UserError:
            return None

    def test_for_one_user(self):
        may, hard = date(2024, 5, 1), date(2023, 12, 31)
        self.assertIsNone(self.day_posted(self.one, may))
        exception = self.add(user_id=self.one)
        self.assertEqual(self.day_posted(self.one, may), may)
        self.assertIsNone(self.day_posted(self.two, may))
        self.assertIsNone(self.day_posted(self.boss, may))
        self.assertIsNone(self.day_posted(self.one, hard), "nothing opens that")
        left = exception.end_datetime - fields.Datetime.now()
        self.assertTrue(timedelta(minutes=59) < left <= timedelta(hours=1))
        self.assertEqual(exception.create_uid, self.boss)
        # in the log of the company, by Community
        log = self.company.message_ids[0]
        self.assertIn("pan_lock_one", log.body)
        self.assertIn("Correction for the accountant", log.body)
        self.assertEqual(
            log.sudo().tracking_value_ids.old_value_datetime.date(), date(2024, 6, 30)
        )

    def test_for_everybody_and_a_part_of_the_period(self):
        self.add(scope="everybody", lock_date=date(2024, 3, 31), duration="forever")
        for user in (self.one, self.two, self.boss):
            self.assertEqual(self.day_posted(user, date(2024, 4, 1)), date(2024, 4, 1))
            self.assertIsNone(self.day_posted(user, date(2024, 3, 31)))

    def test_revoke(self):
        exception = self.add(user_id=self.one)
        screen = self.screen()
        self.assertEqual(screen.exception_ids, exception)
        self.assertIn("pan_lock_one", exception.valid_for)
        action = (
            exception.with_user(self.boss)
            .with_context(lock_wizard_id=screen.id)
            .action_pan_revoke()
        )
        self.assertEqual(action["res_id"], screen.id)
        self.env.invalidate_all()
        self.assertEqual(exception.state, "revoked")
        self.assertFalse(self.screen().exception_ids)
        self.assertIn("revoked", self.company.message_ids[0].body)
        self.assertIsNone(self.day_posted(self.one, date(2024, 5, 1)))
        count = len(self.company.message_ids)
        exception.with_user(self.boss).action_pan_revoke()
        self.assertEqual(len(self.company.message_ids), count, "once")

    def test_expires(self):
        end = fields.Datetime.now() + timedelta(days=2)
        exception = self.add(user_id=self.one, duration="until", end_datetime=end)
        self.assertEqual(exception.end_datetime, end)
        self.assertEqual(self.screen().exception_ids, exception)
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE account_lock_exception SET end_datetime = now() at time zone 'utc' - "
            "interval '1 minute' WHERE id = %s",
            exception.ids,
        )
        self.env.invalidate_all()
        self.assertFalse(self.screen().exception_ids)
        self.assertIsNone(self.day_posted(self.one, date(2024, 5, 1)))

    def test_each_lock_date(self):
        """Of sales, not of the rest"""
        self.company.sudo().write(
            {
                "fiscalyear_lock_date": False,
                "sale_lock_date": date(2024, 6, 30),
                "purchase_lock_date": date(2024, 6, 30),
            }
        )
        self.add(user_id=self.one, lock_date_field="sale_lock_date")
        may = date(2024, 5, 1)
        self.assertEqual(self.day_posted(self.one, may, "default_journal_sale"), may)
        self.assertIsNone(self.day_posted(self.one, may, "default_journal_purchase"))
        with self.assertRaisesRegex(UserError, "not set"):
            self.add(lock_date_field="tax_lock_date")

    def test_refused(self):
        with self.assertRaisesRegex(UserError, "before"):
            self.add(lock_date=date(2024, 6, 30))
        with self.assertRaisesRegex(UserError, "still to come"):
            self.add(duration="until", end_datetime="2024-01-01 00:00:00")
        self.assertNotIn(
            "hard_lock_date",
            dict(self.env["pan.lock.exception"]._fields["lock_date_field"].selection),
        )
        stranger = new_test_user(self.env, login="pan_lock_stranger")
        stranger.write(
            {
                "company_ids": [Command.set(self.env.ref("base.main_company").ids)],
                "company_id": self.env.ref("base.main_company").id,
            }
        )
        if self.company not in stranger.company_ids:
            with self.assertRaisesRegex(UserError, "user of"):
                self.add(user_id=stranger)
        self.company.sudo().hard_lock_date = date(2024, 6, 30)
        with self.assertRaisesRegex(UserError, "hard lock date"):
            self.add()

    def test_who_may(self):
        exception = self.add(user_id=self.one)
        vals = {
            "company_id": self.company.id,
            "lock_date_field": "fiscalyear_lock_date",
            "reason": "Me",
        }
        readonly = self.make_user("pan_lock_read", "account.group_account_readonly")
        invoicing = self.make_user("pan_lock_inv", "account.group_account_invoice")
        for user in (self.one, readonly, invoicing):
            with self.assertRaises(AccessError), self.env.cr.savepoint():
                self.env["pan.lock.exception"].with_user(user).create(vals).action_add()
            with self.assertRaises(UserError), self.env.cr.savepoint():
                exception.with_user(user).action_pan_revoke()
        self.assertEqual(exception.state, "active")
        # the administrator of another company
        other = self.env["res.company"].create({"name": "Second"})
        boss = self.make_user("pan_lock_other", "account.group_account_manager")
        boss.write({"company_ids": [Command.set(other.ids)], "company_id": other.id})
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            self.env["pan.lock.exception"].with_user(boss).create(vals).action_add()
        with self.assertRaises(AccessError), self.env.cr.savepoint():
            exception.with_user(boss).action_pan_revoke()

    def test_the_dates_saved_again(self):
        """Update with the dates as they were leaves the exceptions alone; another date
        makes Community carry them over."""
        exception = self.add(user_id=self.one)
        self.screen().execute()
        self.assertEqual(self.screen().exception_ids, exception)
        screen = self.screen()
        screen.fiscalyear_lock_date = date(2024, 7, 31)
        screen.execute()
        self.env.invalidate_all()
        self.assertEqual(self.company.fiscalyear_lock_date, date(2024, 7, 31))
        carried = self.screen().exception_ids
        self.assertEqual(len(carried), 1)
        self.assertEqual(carried.company_lock_date, date(2024, 7, 31))
        self.assertEqual(self.day_posted(self.one, date(2024, 7, 5)), date(2024, 7, 5))
        screen = self.screen()
        screen.fiscalyear_lock_date = False
        screen.execute()
        self.assertFalse(self.company.fiscalyear_lock_date)

    def test_dates_of_another_company(self):
        other = self.setup_other_company(name="Other")["company"]
        other.sudo().fiscalyear_lock_date = date(2024, 3, 31)
        Window = self.env["pan.lock.exception"].with_user(self.boss)
        vals = {
            "company_id": other.id,
            "lock_date_field": "fiscalyear_lock_date",
            "reason": "x",
        }
        with self.assertRaises(AccessError):
            Window.create(vals)
        with self.assertRaises(AccessError):
            Window.onchange(vals, ["company_id"], {"company_lock_date": {}})
