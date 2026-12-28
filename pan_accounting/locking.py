# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from datetime import timedelta

from odoo import fields
from odoo.service.model import PG_CONCURRENCY_EXCEPTIONS_TO_RETRY as CONFLICT
from odoo.tools import SQL


def wait_for(records):
    """Nobody else is changing these now. The second of two at once waits here. When the
    first one is done, the database refuses the second, Odoo starts it again, and it then
    sees what the first one did: so look at the records after this, not before. A lock
    alone is not enough: a transaction that began earlier would go on with what it saw.
    lock_for_update of core does not wait, and its message is for a programmer.
    What only points at them, as a new invoice does at its company, goes on."""
    if records:
        records.flush_recordset()
        records.env.cr.execute(
            SQL(
                """UPDATE %(table)s SET write_date = write_date
                    WHERE id IN (SELECT id FROM %(table)s WHERE id IN %(ids)s
                                  ORDER BY id FOR NO KEY UPDATE)""",
                table=SQL.identifier(records._table),
                ids=tuple(records.ids),
            )
        )
        records.invalidate_recordset()


def take_free(records):
    """For a scheduled job: the records that nobody works on, and nobody else takes now.
    One that somebody changed since this transaction began is not free either: the
    database refuses it, and without the savepoint the job would be over."""

    def take(some):
        with records.env.cr.savepoint():
            return some.try_lock_for_update(allow_referencing=True)

    try:
        free = take(records)
    except CONFLICT:
        free = records.browse()
        for record in records:
            try:
                free |= take(record)
            except CONFLICT:
                continue
    free.invalidate_recordset()
    return free


def try_again(env, minutes=5):
    """The scheduled job that runs now runs again soon, for what it had to leave out. Not
    tomorrow. Without a job, nothing."""
    if job := env.context.get("cron_id"):
        now = fields.Datetime.now()
        waiting = [("cron_id", "=", job), ("call_at", ">", now)]
        if not env["ir.cron.trigger"].sudo().search_count(waiting, limit=1):
            at = now + timedelta(minutes=minutes)
            env["ir.cron"].sudo().browse(job)._trigger(at)
