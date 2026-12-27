# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

import logging
import re

from odoo import SUPERUSER_ID, api

_logger = logging.getLogger(__name__)

MODULE = "pan_accounting_statements"
TAGS = ("operating", "investing", "financing")
PROFIT = (
    "('income', 'income_other', 'expense', 'expense_direct_cost', "
    "'expense_depreciation', 'expense_other')"
)
TAGGED = (
    "('asset_receivable', 'asset_current', 'asset_prepayments', 'asset_fixed', "
    "'asset_non_current', 'liability_payable', 'liability_credit_card', "
    "'liability_current', 'liability_non_current', 'equity', 'equity_unaffected')"
)


def _tags(*names, end=""):
    refs = ", ".join(f"ref('account.account_tag_{name}').id" for name in names)
    return f"({refs}{end})"


def _untagged(condition):
    return (
        f"-balp[('account_type', {condition}), ('tag_ids', 'not in', {_tags(*TAGS)})]"
    )


def _tagged(name, before=""):
    return (
        f" - balp[('account_type', 'in', {TAGGED}), "
        f"('tag_ids', 'in', {_tags(name, end=',')}){before}]"
    )


# The cash flow statement as 19.0.1.0.0 had it
OURS = {
    "result": f"-balp[('account_type', 'in', {PROFIT})]",
    "depreciation": "balp[('account_type', '=', 'expense_depreciation')]",
    "receivables": _untagged("'=', 'asset_receivable'"),
    "payables": _untagged("'=', 'liability_payable'"),
    "current": _untagged(
        "'in', ('asset_current', 'asset_prepayments', 'liability_credit_card', "
        "'liability_current')"
    )
    + _tagged("operating"),
    "operating": "result + depreciation + receivables + payables + current",
    "fixed": _untagged("'in', ('asset_fixed', 'asset_non_current')")
    + _tagged("investing", f", ('tag_ids', 'not in', {_tags('operating', end=',')})"),
    "written_off": "-depreciation",
    "investing": "fixed + written_off",
    "loans": _untagged("'=', 'liability_non_current'")
    + _tagged(
        "financing",
        f", ('tag_ids', 'not in', {_tags('operating', 'investing', end=',')})",
    ),
    "equity": _untagged("'in', ('equity', 'equity_unaffected')"),
    "financing": "loans + equity",
    "net": "operating + investing + financing",
}


def migrate(cr, version):
    """Entries that only change the value of an asset leave the cash flow statement. All
    rows change together, or the statement does not add up: one that somebody changed the
    amounts of stays as it is."""
    env = api.Environment(cr, SUPERUSER_ID, {})
    report = env.ref(f"{MODULE}.mis_report_cash_flow", raise_if_not_found=False)
    if not report:
        return
    rows = {
        name: env.ref(f"{MODULE}.mis_report_cash_flow_{name}", raise_if_not_found=False)
        for name in OURS
    }
    if "value_changes" in report.kpi_ids.mapped("name") or any(
        not row
        or row.report_id != report
        or row.name != name
        or row.expression != OURS[name]
        for name, row in rows.items()
    ):
        _logger.info(
            "The cash flow statement was changed here and stays as it is: a change in the "
            "value of an asset still counts as cash in it."
        )
        return
    for name in ("depreciation", "receivables", "payables", "current") + (
        "fixed",
        "loans",
        "equity",
    ):
        rows[name].expression = re.sub(
            r"\)\](?= - balp|$)", ")][('pan_no_cash', '=', False)]", OURS[name]
        )
    rows["operating"].expression = OURS["operating"].replace(
        "depreciation", "depreciation + value_changes"
    )
    depreciation = rows["depreciation"]
    row = depreciation.create(
        {
            "report_id": report.id,
            "sequence": 25,
            "name": "value_changes",
            "description": "Changes in Value of Assets",
            "expression": (
                f"balp[('account_type', 'in', {PROFIT})][('pan_no_cash', '=', True)]"
            ),
            "type": "num",
            "compare_method": "pct",
            "accumulation_method": "sum",
            "auto_expand_accounts": True,
            "auto_expand_accounts_style_id": (
                depreciation.auto_expand_accounts_style_id.id
            ),
        }
    )
    env["ir.model.data"].create(
        {
            "module": MODULE,
            "name": "mis_report_cash_flow_value_changes",
            "model": row._name,
            "res_id": row.id,
            "noupdate": True,
        }
    )
