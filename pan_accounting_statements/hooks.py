# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).


def uninstall_hook(env):
    """A report of the user that is built on one of ours keeps it, with its rows."""
    Data = env["ir.model.data"]
    ours = [("module", "=", "pan_accounting_statements")]
    instances = Data.search([*ours, ("model", "=", "mis.report.instance")])
    reports = Data.search([*ours, ("model", "=", "mis.report")])
    reports = env["mis.report"].browse(reports.mapped("res_id"))
    others = env["mis.report.instance"].search(
        [
            ("id", "not in", instances.mapped("res_id")),
            ("report_id", "in", reports.ids),
        ]
    )
    parts = env["mis.report.subreport"].search(
        [("subreport_id", "in", reports.ids), ("report_id", "not in", reports.ids)]
    )
    used = others.report_id | parts.subreport_id
    kept = Data
    for records in (used, used.kpi_ids, used.query_ids, used.subkpi_ids):
        kept |= Data.search(
            [*ours, ("model", "=", records._name), ("res_id", "in", records.ids)]
        )
    kept.unlink()
    # The forecast is our own code: in a report that stays it would be an error.
    env["mis.report.kpi.expression"].search(
        [("name", "like", "due_within(")]
    ).kpi_id.unlink()
