# Copyright 2026 Pantalytics B.V.
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).


def migrate(cr, version):
    """Files that were made before this version are XAF 3.2"""
    cr.execute(
        "ALTER TABLE xaf_auditfile_export ADD COLUMN IF NOT EXISTS version varchar"
    )
    cr.execute(
        "UPDATE xaf_auditfile_export SET "
        "version = CASE WHEN date_generated IS NULL THEN '4.0' ELSE '3.2' END, "
        "name = COALESCE(name, 'Auditfile') WHERE version IS NULL"
    )
