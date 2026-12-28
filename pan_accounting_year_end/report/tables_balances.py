# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import fields, models
from odoo.fields import Command

RESULT = ("income", "expense")


class PanYearReport(models.TransientModel):
    _inherit = "pan.year.report"

    # --- Balance sheet, profit and loss: the reports there are ----------------------------

    def _pan_sheet_balance_sheet(self):
        return self._pan_mis("mis_report_bs", self.env._("Balance Sheet"))

    def _pan_sheet_profit_loss(self):
        return self._pan_mis("mis_report_pl", self.env._("Profit and Loss"))

    def _pan_mis(self, name, title):
        report = self.env.ref(f"pan_accounting.{name}", raise_if_not_found=False)
        if not report:
            return None
        companies = self.company_ids
        instance = (
            self.env["mis.report.instance"]
            .sudo()
            .with_company(companies[:1])
            .with_context(allowed_company_ids=companies.ids)
            .create(
                {
                    "name": title,
                    "report_id": report.id,
                    "temporary": True,
                    "company_id": companies[0].id,
                    "multi_company": len(companies) > 1,
                    "company_ids": [Command.set(companies.ids)]
                    if len(companies) > 1
                    else False,
                    "date": self.date_to,
                    "comparison_mode": True,
                    "no_auto_expand_accounts": False,
                    "period_ids": [
                        Command.create(
                            {
                                "name": str(end),
                                "sequence": index,
                                "mode": "fix",
                                "manual_date_from": start,
                                "manual_date_to": end,
                            }
                        )
                        for index, (start, end) in enumerate(
                            (
                                (self.date_from, self.date_to),
                                (self.compare_from, self.compare_to),
                            )
                        )
                    ],
                }
            )
        )
        rows = []
        for row in instance._compute_matrix().iter_rows():
            cells = [
                float(cell.val) if cell and isinstance(cell.val, (int, float)) else 0.0
                for cell in row.iter_cells()
            ]
            if row.account_id and all(self._pan_zero(value) for value in cells):
                continue
            kind = "line" if row.account_id else "section"
            rows.append((kind, [row.label, *cells]))
        instance.unlink()
        return {
            "name": title,
            "title": title,
            "blocks": [
                {
                    "title": "",
                    "columns": [
                        ("", "text"),
                        (self._pan_cell(self.date_to, "date"), "money"),
                        (self._pan_cell(self.compare_to, "date"), "money"),
                    ],
                    "rows": rows,
                }
            ],
        }

    # --- Trial balance ----------------------------------------------------------------------

    def _pan_balances(self):
        """Per account: last year, opening, debit, credit and closing. The accounts of the
        result start each year at zero. What they had before, less what was allocated, is
        a line of its own (account None): an entry that allocates a result is on the
        accounts of the type Current Year Earnings, which are in that line too."""
        rows = self._pan_rows(
            """SELECT l.account_id, a.account_type,
                      split_part(a.account_type, '_', 1) AS kind,
                      COALESCE(SUM(l.balance) FILTER (WHERE l.date < %(last_start)s), 0)
                          AS older,
                      COALESCE(SUM(l.balance) FILTER (
                          WHERE l.date BETWEEN %(last_start)s AND %(last_end)s), 0) AS last,
                      COALESCE(SUM(l.debit) FILTER (WHERE l.date >= %(start)s), 0) AS debit,
                      COALESCE(SUM(l.credit) FILTER (WHERE l.date >= %(start)s), 0)
                          AS credit
                 FROM account_move_line l JOIN account_account a ON a.id = l.account_id
                WHERE l.parent_state = 'posted' AND l.company_id IN %(companies)s
                  AND l.date <= %(end)s
             GROUP BY l.account_id, a.id"""
        )
        balances = {}
        earlier = dict.fromkeys(("last", "opening", "debit", "credit"), 0.0)
        for row in rows:
            opening = row["older"] + row["last"]
            if row["account_type"] == "equity_unaffected":
                earlier["last"] += opening
                earlier["opening"] += opening
                earlier["debit"] += row["debit"]
                earlier["credit"] += row["credit"]
                continue
            if row["kind"] in RESULT:
                earlier["last"] += row["older"]
                earlier["opening"] += opening
                last, opening = row["last"], 0.0
            else:
                last = opening
            balances[row["account_id"]] = {
                "type": row["account_type"],
                "last": last,
                "opening": opening,
                "debit": row["debit"],
                "credit": row["credit"],
                "closing": opening + row["debit"] - row["credit"],
            }
        balances[None] = {
            "type": "equity",
            **earlier,
            "closing": earlier["opening"] + earlier["debit"] - earlier["credit"],
        }
        return balances

    def _pan_sheet_trial_balance(self):
        _ = self.env._
        balances = self._pan_balances()
        names = {
            account.id: name
            for account, name in self._pan_accounts(filter(None, balances))
        }
        columns = ("last", "opening", "debit", "credit", "closing")

        def cells(name, values):
            return [
                name,
                *(values[column] for column in columns),
                values["closing"] - values["last"],
            ]

        def add(lines):
            return {column: sum(line[column] for line in lines) for column in columns}

        rows, everything = [], []
        for title, wanted in (
            (_("Balance Sheet"), ("asset", "liability", "equity")),
            (_("Profit and Loss"), RESULT),
            (_("Off-Balance Sheet"), ("off",)),
        ):
            lines = [
                (names[key], balances[key])
                for key in names
                if balances[key]["type"].split("_")[0] in wanted
            ]
            if "equity" in wanted:
                lines.append(
                    (_("Result of earlier years, not allocated"), balances[None])
                )
            lines = [
                line
                for line in lines
                if not all(self._pan_zero(line[1][column]) for column in columns)
            ]
            if not lines:
                continue
            rows.append(("section", [title]))
            rows += [("line", cells(*line)) for line in lines]
            total = add([line[1] for line in lines])
            rows.append(("subtotal", cells(_("Total %s", title), total)))
            everything += [line[1] for line in lines]
        total = add(everything)
        rows.append((self._pan_difference(total["closing"]), cells(_("Total"), total)))
        return {
            "name": _("Trial Balance"),
            "title": _("Trial Balance with Last Year"),
            "blocks": [
                {
                    "title": "",
                    "columns": [
                        (_("Account"), "text"),
                        (_("Last Year"), "money"),
                        (_("Opening"), "money"),
                        (_("Debit"), "money"),
                        (_("Credit"), "money"),
                        (_("Closing"), "money"),
                        (_("Movement"), "money"),
                    ],
                    "rows": rows,
                }
            ],
        }

    # --- Equity -------------------------------------------------------------------------------

    def _pan_sheet_equity(self):
        _ = self.env._
        balances = self._pan_balances()
        equity = {
            key: line
            for key, line in balances.items()
            if key and line["type"].startswith("equity")
        }
        lines = [
            (name, equity[account.id]) for account, name in self._pan_accounts(equity)
        ]
        lines.append((_("Result of earlier years, not allocated"), balances[None]))
        rows = [
            (
                "line",
                [
                    name,
                    -line["opening"],
                    line["credit"],
                    -line["debit"],
                    -line["closing"],
                ],
            )
            for name, line in lines
        ]
        result = -sum(
            line["closing"]
            for line in balances.values()
            if line["type"].split("_")[0] in RESULT
        )
        rows.append(
            (
                "line",
                [
                    _("Result of this year"),
                    0,
                    max(result, 0.0),
                    min(result, 0.0),
                    result,
                ],
            )
        )
        rows = [row for row in rows if any(not self._pan_zero(v) for v in row[1][1:])]
        rows.append(
            (
                "total",
                [_("Equity"), *(sum(row[1][i] for row in rows) for i in range(1, 5))],
            )
        )
        blocks = [
            {
                "title": "",
                "columns": [
                    (_("Account"), "text"),
                    (_("Opening"), "money"),
                    (_("Increase"), "money"),
                    (_("Decrease"), "money"),
                    (_("Closing"), "money"),
                ],
                "rows": rows,
            }
        ]
        if self.show_items:
            items = self._pan_rows(
                """SELECT l.date, m.name AS entry, l.account_id, l.name, l.balance
                     FROM account_move_line l JOIN account_move m ON m.id = l.move_id
                     JOIN account_account a ON a.id = l.account_id
                    WHERE l.parent_state = 'posted' AND l.company_id IN %(companies)s
                      AND a.account_type LIKE 'equity%%' AND l.balance != 0
                      AND l.date BETWEEN %(start)s AND %(end)s
                 ORDER BY l.date, m.name, l.id"""
            )
            names = {
                account.id: name
                for account, name in self._pan_accounts(
                    item["account_id"] for item in items
                )
            }
            blocks.append(
                {
                    "title": _("Entries"),
                    "columns": [
                        (_("Date"), "date"),
                        (_("Journal Entry"), "text"),
                        (_("Account"), "text"),
                        (_("Label"), "text"),
                        (_("Amount"), "money"),
                    ],
                    "rows": [
                        (
                            "line",
                            [
                                fields.Date.to_date(item["date"]),
                                item["entry"],
                                names[item["account_id"]],
                                item["name"],
                                -item["balance"],
                            ],
                        )
                        for item in items
                    ],
                }
            )
        return {"name": _("Equity"), "title": _("Equity"), "blocks": blocks}
