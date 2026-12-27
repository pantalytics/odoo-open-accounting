# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import SUPERUSER_ID, api
from odoo.tools.convert import convert_file

MODULE = "pan_accounting_statements"


def migrate(cr, version):
    """The report is the user's, so an update does not touch it. The new line comes once,
    in a report that is still there."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    report = env.ref(f"{MODULE}.mis_report_summary", raise_if_not_found=False)
    if report and "cash_forecast" not in report.kpi_ids.mapped("name"):
        convert_file(env, MODULE, "data/cash_forecast.xml", {}, mode="init")
