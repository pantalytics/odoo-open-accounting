# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo.tools import SQL


def wait_for(records):
    """Nobody else is changing these now. The second of two at once waits here. When the
    first one is done, the database refuses the second, Odoo starts it again, and it then
    sees what the first one did: so look at the records after this, not before. A lock
    alone is not enough: a transaction that began earlier would go on with what it saw.
    lock_for_update of core does not wait, and its message is for a programmer."""
    if records:
        records.flush_recordset()
        records.env.cr.execute(
            SQL(
                """UPDATE %(table)s SET write_date = write_date
                    WHERE id IN (SELECT id FROM %(table)s WHERE id IN %(ids)s
                                  ORDER BY id FOR UPDATE)""",
                table=SQL.identifier(records._table),
                ids=tuple(records.ids),
            )
        )
        records.invalidate_recordset()
