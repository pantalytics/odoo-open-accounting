# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from collections import defaultdict

from odoo import models
from odoo.tools import SQL

# The rubrieken with turnover of the company itself; 2a, 4a and 4b are purchases
SOLD = ("1a", "1b", "1c", "1d", "1e", "3a", "3b", "3c")
BOUGHT = ("2a", "4a", "4b")


class PanYearReport(models.TransientModel):
    _inherit = "pan.year.report"

    def _pan_sheet_vat(self):
        _ = self.env._
        blocks = [self._pan_revenue_per_account(), self._pan_per_tax()]
        if self._pan_dutch():
            tagged = self._pan_tagged()
            blocks += [self._pan_bridge(tagged), *self._pan_rubrieken(tagged)]
        return {
            "name": _("Turnover and VAT"),
            "title": _("Turnover and VAT Returns")
            if self._pan_dutch()
            else _("Turnover and VAT"),
            "blocks": blocks,
        }

    def _pan_dutch(self):
        """The companies with a Dutch return. The comparison is about them only: the sales
        of the others are on no Dutch return."""
        companies = self.company_ids
        if "l10n.nl.vat.statement" not in self.env:
            return companies.browse()
        return companies.filtered(
            lambda company: company.account_fiscal_country_id.code == "NL"
        )

    def _pan_revenue_per_account(self):
        """Per revenue account and tax what was booked"""
        _ = self.env._
        found = self._pan_rows(
            """SELECT l.account_id, taxes.ids, -SUM(l.balance) AS amount
                 FROM account_move_line l
                 JOIN account_account a ON a.id = l.account_id
                 JOIN LATERAL (
                      SELECT COALESCE(ARRAY_AGG(r.account_tax_id
                                                ORDER BY r.account_tax_id), '{}') AS ids
                        FROM account_move_line_account_tax_rel r
                       WHERE r.account_move_line_id = l.id) taxes ON TRUE
                WHERE l.parent_state = 'posted' AND l.company_id IN %(companies)s
                  AND l.date BETWEEN %(start)s AND %(end)s
                  AND a.account_type IN ('income', 'income_other')
             GROUP BY l.account_id, taxes.ids"""
        )
        names = {
            account.id: name
            for account, name in self._pan_accounts(row["account_id"] for row in found)
        }
        rows = []
        for row in found:
            if self._pan_zero(row["amount"]):
                continue
            taxes = self.env["account.tax"].sudo().browse(row["ids"])
            rows.append(
                (
                    "line",
                    [
                        names[row["account_id"]],
                        ", ".join(taxes.mapped("name")) or _("No tax"),
                        row["amount"],
                    ],
                )
            )
        rows.sort(key=lambda row: (row[1][0], row[1][1]))
        rows.append(("total", [_("Total"), None, sum(row[1][2] for row in rows)]))
        return {
            "title": _("Revenue per Account"),
            "columns": [
                (_("Account"), "text"),
                (_("Tax"), "text"),
                (_("Amount"), "money"),
            ],
            "rows": rows,
        }

    def _pan_per_tax(self):
        """Per sales tax the turnover, on whatever account, and the VAT"""
        _ = self.env._
        found = self._pan_rows(
            """SELECT tax, SUM(revenue) AS revenue, SUM(other) AS other, SUM(vat) AS vat
                 FROM (
                      SELECT r.account_tax_id AS tax,
                             CASE WHEN a.account_type IN ('income', 'income_other')
                                  THEN -l.balance ELSE 0 END AS revenue,
                             CASE WHEN a.account_type IN ('income', 'income_other')
                                  THEN 0 ELSE -l.balance END AS other,
                             0 AS vat
                        FROM account_move_line l
                        JOIN account_account a ON a.id = l.account_id
                        JOIN account_move_line_account_tax_rel r
                          ON r.account_move_line_id = l.id
                       WHERE l.parent_state = 'posted' AND l.company_id IN %(companies)s
                         AND l.date BETWEEN %(start)s AND %(end)s
                   UNION ALL
                      SELECT COALESCE(g.id, l.tax_line_id), 0, 0, -l.balance
                        FROM account_move_line l
                   LEFT JOIN account_tax g ON g.id = l.group_tax_id
                       WHERE l.parent_state = 'posted' AND l.company_id IN %(companies)s
                         AND l.tax_line_id IS NOT NULL
                         AND l.date BETWEEN %(start)s AND %(end)s) amounts
                 JOIN account_tax t ON t.id = amounts.tax
                WHERE t.type_tax_use = 'sale'
             GROUP BY tax, t.sequence
             ORDER BY t.sequence, tax"""
        )
        taxes = self.env["account.tax"].sudo()
        rows = [
            (
                "line",
                [
                    taxes.browse(row["tax"]).display_name,
                    row["revenue"],
                    row["other"],
                    row["vat"],
                ],
            )
            for row in found
        ]
        sums = [sum(row[1][i] for row in rows) for i in (1, 2, 3)]
        rows.append(("total", [_("Total"), *sums]))
        return {
            "title": _("Turnover per Tax"),
            "columns": [
                (_("Tax"), "text"),
                (_("On Revenue Accounts"), "money"),
                (_("On Other Accounts"), "money"),
                (_("VAT"), "money"),
            ],
            "rows": rows,
        }

    # --- The Netherlands ----------------------------------------------------------------------

    def _pan_statements(self):
        """The returns of this fiscal year that are posted, also one that another company
        files for these"""
        dutch = self._pan_dutch()
        return (
            self.env["l10n.nl.vat.statement"]
            .sudo()
            .search(
                [
                    "|",
                    ("company_id", "in", dutch.ids),
                    "&",
                    ("multicompany_fiscal_unit", "=", True),
                    ("fiscal_unit_company_ids", "in", dutch.ids),
                    ("state", "in", ("posted", "final")),
                    ("from_date", ">=", self.date_from),
                    ("to_date", "<=", self.date_to),
                ]
            )
        )

    def _pan_rubriek_tags(self):
        """{tag: (rubriek, column)}, as the return reads them"""
        Statement = self.env["l10n.nl.vat.statement"].sudo()
        return {
            tag: (
                Statement._strip_sign_in_tag_code(code),
                "btw" if column == "btw" else "omzet",
            )
            for tag, (code, column) in Statement._get_tags_map().items()
        }

    def _pan_tagged(self):
        """The items of this year, and those on its returns, per tag. ``chosen`` is false
        for those of a company that is on the same return and not in this report."""
        tags = self._pan_rubriek_tags()
        rows = self._pan_rows(
            """SELECT l.id, l.move_id, l.account_id, l.balance,
                      a.account_type IN ('income', 'income_other') AS revenue,
                      l.date BETWEEN %(start)s AND %(end)s
                          AND l.company_id IN %(companies)s AS this_year,
                      l.company_id IN %(companies)s AS chosen,
                      l.tax_line_id IS NOT NULL OR EXISTS (
                          SELECT 1 FROM account_move_line_account_tax_rel x
                           WHERE x.account_move_line_id = l.id) AS counted,
                      l.l10n_nl_vat_statement_id AS statement,
                      ARRAY_AGG(r.account_account_tag_id) AS tags
                 FROM account_move_line l
                 JOIN account_account a ON a.id = l.account_id
                 JOIN account_account_tag_account_move_line_rel r
                   ON r.account_move_line_id = l.id
                WHERE l.parent_state = 'posted'
                  AND r.account_account_tag_id IN %(tags)s
                  AND (l.date BETWEEN %(start)s AND %(end)s
                           AND l.company_id IN %(companies)s
                       OR l.l10n_nl_vat_statement_id IN %(statements)s)
             GROUP BY l.id, a.id
             ORDER BY l.date, l.id""",
            companies=self._pan_dutch()._ids,
            tags=tuple(tags) or (0,),
            statements=self._pan_statements()._ids or (0,),
        )
        for row in rows:
            row["rubrieken"] = [tags[tag] for tag in row["tags"]]
        return rows

    def _pan_bridge(self, tagged):
        """From the revenue in the books to the turnover on the return"""
        _ = self.env._
        [revenue] = self._pan_rows(
            """SELECT COALESCE(-SUM(l.balance), 0) AS amount
                 FROM account_move_line l JOIN account_account a ON a.id = l.account_id
                WHERE l.parent_state = 'posted' AND l.company_id IN %(companies)s
                  AND l.date BETWEEN %(start)s AND %(end)s
                  AND a.account_type IN ('income', 'income_other')""",
            companies=self._pan_dutch()._ids,
        )
        other, twice, sold = defaultdict(float), 0.0, []
        for row in tagged:
            times = sum(
                column == "omzet" and code in SOLD for code, column in row["rubrieken"]
            )
            if not times or not row["this_year"]:
                continue
            if row["revenue"]:
                sold.append(row["id"])
                twice -= row["balance"] * (times - 1)
            else:
                other[row["account_id"]] -= row["balance"] * times
        without = self._pan_rows(
            """SELECT l.account_id, -SUM(l.balance) AS amount
                 FROM account_move_line l JOIN account_account a ON a.id = l.account_id
                WHERE l.parent_state = 'posted' AND l.company_id IN %(companies)s
                  AND l.date BETWEEN %(start)s AND %(end)s
                  AND a.account_type IN ('income', 'income_other') AND %(rest)s
             GROUP BY l.account_id HAVING SUM(l.balance) != 0""",
            companies=self._pan_dutch()._ids,
            rest=SQL("l.id NOT IN %s", tuple(sold)) if sold else SQL("TRUE"),
        )
        without = {row["account_id"]: -row["amount"] for row in without}
        rows = [("section", [_("Revenue in the books"), revenue["amount"]])]
        total = revenue["amount"]
        for title, amounts in (
            (_("Not on the return: %s"), without),
            (_("On the return, not revenue: %s"), other),
        ):
            for account, name in self._pan_accounts(amounts):
                if not self._pan_zero(amounts[account.id]):
                    rows.append(("line", [title % name, amounts[account.id]]))
                    total += amounts[account.id]
        if not self._pan_zero(twice):
            rows.append(("line", [_("In more than one rubriek"), twice]))
            total += twice
        rows.append(("total", [_("Turnover for the VAT return (1a-1e, 3a-3c)"), total]))
        return {
            "title": _("From Revenue to Turnover"),
            "columns": [("", "text"), (_("Amount"), "money")],
            "rows": rows,
        }

    def _pan_rubrieken(self, tagged):
        _ = self.env._
        statements = self._pan_statements()
        # A return that another company files has only its total: of that, what these
        # companies have on it. What was filled in by hand is of the company that files.
        others = statements.filtered(lambda st: st.company_id not in self.company_ids)
        shared, rest = defaultdict(float), [row for row in tagged if not row["chosen"]]
        tagged = [row for row in tagged if row["chosen"]]
        for row in rest + tagged:
            if not row["counted"]:
                continue
            for key in row["rubrieken"]:
                code, column = key
                positive = code in BOUGHT and column == "omzet" or code == "5b"
                amount = row["balance"] if positive else -row["balance"]
                if row["chosen"] and row["statement"] in others.ids:
                    shared[key] += amount
                elif not row["chosen"] and row["statement"] not in others.ids:
                    shared[key] -= amount
        books, unfiled, elsewhere, foreign = (defaultdict(float) for _x in range(4))
        for row in tagged:
            filed = row["statement"] in statements.ids
            for key in row["rubrieken"]:
                code, column = key
                bought = code in BOUGHT and column == "omzet"
                positive = bought or code == "5b"
                amount = row["balance"] if positive else -row["balance"]
                if row["this_year"]:
                    books[key] += amount
                    if not row["statement"]:
                        unfiled[key] += amount
                    elif not filed:
                        elsewhere[key] += amount
                elif filed:
                    foreign[key] -= amount
        returns = shared
        known = {code for code, _column in self._pan_rubriek_tags().values()}
        for line in (statements - others).line_ids:
            if line.code in known:
                returns[line.code, "omzet"] += line.omzet
                returns[line.code, "btw"] += line.btw
        rows = []
        for key in sorted(
            {*books, *returns}, key=lambda key: (key[0], key[1] == "btw")
        ):
            code, column = key
            difference = books[key] - returns[key]
            named = unfiled[key] + elsewhere[key] + foreign[key]
            cells = [
                books[key],
                returns[key],
                difference,
                unfiled[key],
                elsewhere[key] + foreign[key],
                difference - named,
            ]
            if all(self._pan_zero(value) for value in cells):
                continue
            name = _("%s VAT", code) if column == "btw" else _("%s turnover", code)
            kind = "line" if self._pan_zero(difference) else "alert"
            rows.append((kind, [name, *cells]))
        blocks = [
            {
                "title": _("Books and VAT Returns"),
                "columns": [
                    (_("Rubriek"), "text"),
                    (_("Books"), "money"),
                    (_("Returns"), "money"),
                    (_("Difference"), "money"),
                    (_("On No Return"), "money"),
                    (_("Other Year"), "money"),
                    (_("Rounding and by Hand"), "money"),
                ],
                "rows": rows,
            }
        ]
        named = [
            (
                "line",
                [
                    statement.to_date,
                    statement.name,
                    "",
                    _("On the return of %s", statement.company_id.name),
                ],
            )
            for statement in others.sorted("to_date")
            if any(row["statement"] == statement.id for row in tagged)
        ]
        moves = self.env["account.move"].sudo()
        for reason, chosen in (
            (
                _("On no return"),
                [r for r in tagged if r["this_year"] and not r["statement"]],
            ),
            (
                _("On a return of another year"),
                [
                    r
                    for r in tagged
                    if r["this_year"]
                    and r["statement"]
                    and r["statement"] not in statements.ids
                ],
            ),
            (
                _("Entry of another year on a return of this year"),
                [r for r in tagged if not r["this_year"]],
            ),
        ):
            for move in moves.browse(dict.fromkeys(row["move_id"] for row in chosen)):
                named.append(
                    (
                        "line",
                        [
                            move.date,
                            move.name,
                            move.partner_id.display_name or "",
                            reason,
                        ],
                    )
                )
        if named:
            blocks.append(
                {
                    "title": _("Entries"),
                    "columns": [
                        (_("Date"), "date"),
                        (_("Journal Entry"), "text"),
                        (_("Contact"), "text"),
                        (_("Reason"), "text"),
                    ],
                    "rows": named,
                }
            )
        return blocks
