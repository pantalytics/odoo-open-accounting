# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""Odoo's own Dutch tax report, as numbers: what Odoo would put in each
rubriek for a company and a period.

The report is Community's ``l10n_nl.tax_report`` (LGPL,
``l10n_nl/data/account_tax_report_data.xml``): an ``account.report`` whose
expressions use two engines, ``tax_tags`` and ``aggregation``. Community has
the definition but not the engine that computes it (that is Enterprise's
``account_reports``), so this module evaluates the two engines itself:

- ``tax_tags``: the sum of the balance of the posted journal items in the
  period carrying the tag, times -1 when the formula starts with ``-``
  (Odoo's ``account.account.tag.balance_negate``). Only exigible items count
  (``account.move.line._get_tax_exigible_domain``), as on Odoo's report.
- ``aggregation``: ``LINE.label`` terms joined by ``+`` and ``-``.

Anything else in the definition (another engine, a subformula, a date scope
other than the period) raises: we do not guess what Odoo would do.

When Enterprise's ``account_reports`` is installed, its own engine computes
the numbers instead and the caller is told so. No Enterprise code is used or
copied here; we only call the report's public computation.
"""

import re

from odoo.exceptions import UserError
from odoo.fields import Domain

REPORT_XMLID = "l10n_nl.tax_report"
COMMUNITY = "community"
ENTERPRISE = "enterprise"
_TERM = re.compile(r"\s*([+-])?\s*([A-Za-z0-9_]+)\.([A-Za-z0-9_]+)\s*")


def parse_aggregation(formula):
    """``"A.tax - B.tax"`` -> ``[(1, "A", "tax"), (-1, "B", "tax")]``."""
    terms, pos = [], 0
    while pos < len(formula):
        match = _TERM.match(formula, pos)
        if not match or (terms and not match.group(1)):
            raise UserError(
                f"Odoo's tax report has a formula we cannot read: {formula!r}"
            )
        sign = -1 if match.group(1) == "-" else 1
        terms.append((sign, match.group(2), match.group(3)))
        pos = match.end()
    return terms


def enterprise_installed(env):
    """Is Enterprise's report engine installed? Never a dependency."""
    module = (
        env["ir.module.module"]
        .sudo()
        .search([("name", "=", "account_reports")], limit=1)
    )
    return module.state == "installed"


def odoo_amounts(env, company_ids, date_from, date_to):
    """{(line code, expression label): amount} for every line of Odoo's
    Dutch tax report, and which engine computed them."""
    report = env.ref(REPORT_XMLID).sudo()
    if enterprise_installed(env):
        return _enterprise_amounts(
            env, report, company_ids, date_from, date_to
        ), ENTERPRISE
    return _community_amounts(env, report, company_ids, date_from, date_to), COMMUNITY


def _community_amounts(env, report, company_ids, date_from, date_to):
    expressions = report.line_ids.expression_ids
    by_key = {(e.report_line_id.code, e.label): e for e in expressions}
    for expr in expressions:
        if expr.engine not in ("tax_tags", "aggregation") or expr.subformula:
            raise UserError(
                f"Odoo's tax report line {expr.report_line_id.code} uses "
                f"{expr.engine} {expr.subformula or ''}, which this module does not evaluate."
            )
        if expr.engine == "tax_tags" and expr.date_scope != "strict_range":
            raise UserError(
                f"Odoo's tax report line {expr.report_line_id.code} has date scope "
                f"{expr.date_scope}, which this module does not evaluate."
            )

    # One query: the balance per tag over the period.
    Line = env["account.move.line"].sudo()
    domain = (
        Domain("company_id", "in", list(company_ids))
        & Domain("parent_state", "=", "posted")
        & Domain("date", ">=", date_from)
        & Domain("date", "<=", date_to)
        & Domain("tax_tag_ids", "in", expressions._get_matching_tags().ids)
        & Line._get_tax_exigible_domain()
    )
    per_tag = {
        tag.id: balance
        for tag, balance in Line._read_group(domain, ["tax_tag_ids"], ["balance:sum"])
    }

    values = {}

    def value(key, seen=()):
        if key in values:
            return values[key]
        if key in seen or key not in by_key:
            raise UserError(
                f"Odoo's tax report refers to {key[0]}.{key[1]}, which we cannot resolve."
            )
        expr = by_key[key]
        if expr.engine == "tax_tags":
            sign = -1 if expr.formula.startswith("-") else 1
            result = sign * sum(
                per_tag.get(tag.id, 0.0) for tag in expr._get_matching_tags()
            )
        else:
            result = sum(
                sign * value((code, label), seen + (key,))
                for sign, code, label in parse_aggregation(expr.formula)
            )
        values[key] = result
        return result

    for key in by_key:
        value(key)
    return values


def _enterprise_amounts(env, report, company_ids, date_from, date_to):
    """Ask Enterprise's engine. Not verified here: no Enterprise source was
    available when this was written (see docs/shadow-run.md)."""
    report = report.with_context(allowed_company_ids=list(company_ids))
    compute = getattr(report, "_compute_expression_totals_for_each_column_group", None)
    if compute is None:
        raise UserError(
            "Enterprise's account_reports is installed but its report engine has "
            "no _compute_expression_totals_for_each_column_group. Compare with "
            "Odoo cannot read its numbers; tell Pantalytics."
        )
    options = report.get_options(
        {
            "date": {
                "date_from": str(date_from),
                "date_to": str(date_to),
                "mode": "range",
                "filter": "custom",
            },
            "integer_rounding_enabled": False,
        }
    )
    expressions = report.line_ids.expression_ids
    totals = compute(expressions, options)
    if len(totals) != 1:
        raise UserError("Odoo's tax report came back with more than one column group.")
    column = next(iter(totals.values()))
    return {
        (expr.report_line_id.code, expr.label): (column.get(expr) or {}).get("value")
        or 0.0
        for expr in expressions
    }
