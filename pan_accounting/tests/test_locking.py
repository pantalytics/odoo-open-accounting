# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""Two at once, with two real connections, and what an old screen may still do."""

from datetime import date
from unittest.mock import patch

from psycopg2.errors import LockNotAvailable, SerializationFailure

from odoo import api, fields
from odoo.exceptions import AccessError
from odoo.sql_db import db_connect
from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger

from odoo.addons.pan_accounting.locking import take_free, wait_for
from odoo.addons.pan_accounting.models import account_asset

from .test_depreciation import AssetCommon


@tagged("post_install", "-at_install")
class TestWaitFor(TransactionCase):
    def one_more(self):
        """The same record, as another request sees it"""
        cr = db_connect(self.env.cr.dbname).cursor()
        self.addCleanup(cr.close)
        cr.execute("SET lock_timeout = '300ms'")
        cr.commit()
        # From here on it sees the database as it is now
        cr.execute("SELECT 1 FROM res_country LIMIT 1")
        return api.Environment(cr, self.env.uid, {}).ref("base.nl")

    @mute_logger("odoo.sql_db")
    def test_second_waits_and_starts_again(self):
        first, second = self.one_more(), self.one_more()
        wait_for(first)
        with self.assertRaises(LockNotAvailable):
            wait_for(second)
        second.env.cr.rollback()
        late = self.one_more()
        first.env.cr.commit()
        # Odoo starts a request again after this error, up to five times
        with self.assertRaises(SerializationFailure):
            wait_for(late)
        late.env.cr.rollback()
        wait_for(late)
        late.env.cr.rollback()

    def test_nothing_to_wait_for(self):
        wait_for(self.env["res.country"])

    @mute_logger("odoo.sql_db")
    def test_a_job_leaves_out_what_is_taken(self):
        """Held by a user, or changed since the job began: the others go on"""
        job, held, late = self.one_more(), self.one_more(), self.one_more()
        be, de = job.env.ref("base.be"), job.env.ref("base.de")
        # So that the database has no lock on it already
        wait_for(held)
        self.assertEqual(take_free(job | be | de), be | de)
        job.env.cr.rollback()
        held.env.cr.rollback()
        job.env.cr.execute("SELECT 1 FROM res_country LIMIT 1")
        wait_for(late)
        late.env.cr.commit()
        self.assertEqual(take_free(job | be | de), be | de)
        job.env.cr.rollback()
        self.assertEqual(take_free(job | be | de), job | be | de)
        job.env.cr.rollback()

    def test_a_new_record_does_not_wait(self):
        """What only points at the record goes on, as a new invoice at its company"""
        first, second = self.one_more(), self.one_more()
        wait_for(first)
        second.env.cr.execute(
            "SELECT 1 FROM res_country WHERE id = %s FOR KEY SHARE", [second.id]
        )
        second.env.cr.rollback()
        first.env.cr.rollback()


@tagged("post_install", "-at_install")
class TestDepreciationOnce(AssetCommon):
    def entries(self, line):
        """Entries of the depreciation of that day, in the books"""
        self.env.flush_all()
        self.env.cr.execute(
            """SELECT COUNT(DISTINCT m.id), SUM(l.debit) FROM account_move m
                 JOIN account_move_line l ON l.move_id = m.id
                WHERE m.journal_id = %s AND m.date = %s""",
            [self.profile.journal_id.id, line.line_date],
        )
        return self.env.cr.fetchone()

    def test_old_screen(self):
        line = self.lines[0].with_user(self.bookkeeper)
        self.assertTrue(line.create_move())
        self.assertFalse(line.create_move())
        self.assertEqual(self.entries(line), (1, 100))

    def test_two_at_once(self):
        """The other one posts it while this one waits"""
        line = self.lines[0].with_user(self.bookkeeper)
        for button in (
            line.create_move,
            lambda: line.asset_id._compute_entries(date(2025, 1, 31)),
        ):
            waited = []

            def other_was_first(lines, waited=waited):
                if lines and not waited:
                    waited.append(lines)
                    lines[:1].create_move()
                wait_for(lines)

            with patch.object(account_asset, "wait_for", other_was_first):
                button()
            self.assertTrue(waited)
            self.assertEqual(self.entries(line), (1, 100))
            line.move_id.with_context(force_delete=True).sudo().button_draft()
            line.sudo().unlink_move()

    def test_night_goes_on(self):
        """Somebody has the first line open, and changes what the second one needs"""
        cron = self.env.ref("account_asset_management.ir_cron_assets_generator")
        lines, create = type(self.lines), type(self.env["account.move"]).create
        moves = []

        def one_is_changed(moves_, vals_list):
            moves.append(vals_list)
            if len(moves) == 1:
                raise SerializationFailure("changed by somebody else")
            return create(moves_, vals_list)

        def without_the_first(records):
            return records - self.lines[0]

        self.assertTrue(lines)
        with (
            patch.object(account_asset, "take_free", without_the_first),
            patch.object(type(self.env["account.move"]), "create", one_is_changed),
            self.enter_registry_test_mode(),
        ):
            cron.method_direct_trigger()
        self.env.invalidate_all()
        self.assertFalse(self.lines[:2].move_id)
        self.assertEqual(self.lines[2:].mapped("move_check"), [True] * 10)
        self.assertEqual(len(self.again(cron)), 1)
        with self.enter_registry_test_mode():
            cron.method_direct_trigger()
        self.env.invalidate_all()
        self.assertEqual(self.lines.mapped("move_check"), [True] * 12)

    def again(self, cron):
        return self.env["ir.cron.trigger"].search(
            [("cron_id", "=", cron.id), ("call_at", ">", fields.Datetime.now())]
        )

    def test_entries_of_the_day_go_on(self):
        """The job of Odoo that posts the drafts of a loan and of a deferral"""
        cron = self.env.ref("account.ir_cron_auto_post_draft_entry")
        with (
            patch.object(
                type(self.env["account.move"]),
                "_post",
                side_effect=SerializationFailure("changed by somebody else"),
            ),
            self.enter_registry_test_mode(),
        ):
            cron.method_direct_trigger()
        self.assertEqual(len(self.again(cron)), 1)

    def test_lines_of_another_company(self):
        with self.assertRaises(AccessError):
            self.lines[0].with_user(self.stranger).create_move()
