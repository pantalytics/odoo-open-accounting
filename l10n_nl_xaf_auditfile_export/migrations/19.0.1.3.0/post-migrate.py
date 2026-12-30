# Copyright 2026 Pantalytics B.V.
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """A note on the files that were made before this version"""
    env = api.Environment(cr, SUPERUSER_ID, {})
    env["xaf.auditfile.export"].search(
        [("date_generated", "!=", False), ("version", "=", "3.2")]
    )._note_old_version()
