# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""Two at once, with two real connections, and what an old screen may still do."""

from datetime import date
from unittest.mock import patch

from psycopg2.errors import LockNotAvailable, SerializationFailure

from odoo import api
from odoo.exceptions import AccessError
from odoo.sql_db import db_connect
from odoo.tests import TransactionCase, tagged
from odoo.tools import mute_logger

from odoo.addons.pan_accounting.locking import wait_for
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

    def test_lines_of_another_company(self):
        with self.assertRaises(AccessError):
            self.lines[0].with_user(self.stranger).create_move()
