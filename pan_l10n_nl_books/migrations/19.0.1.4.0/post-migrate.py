# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import SUPERUSER_ID, api


def migrate(cr, version):
    """A note on the posted returns that had a turnover with the wrong sign"""
    env = api.Environment(cr, SUPERUSER_ID, {})
    env["l10n.nl.vat.statement"].search(
        [("state", "in", ("posted", "final"))]
    )._pan_note_turnover_sign()
