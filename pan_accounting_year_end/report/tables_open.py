# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from collections import defaultdict

from odoo import models
from odoo.tools import SQL

AGES = (0, 30, 60, 90)
SPECIFIED = (
    "asset_current",
    "asset_prepayments",
    "asset_non_current",
    "liability_current",
    "liability_non_current",
)


class PanYearReport(models.TransientModel):
    _inherit = "pan.year.report"

    # --- Receivables and payables -------------------------------------------------------------

    def _pan_sheet_receivable(self):
        return self._pan_open("asset_receivable", 1, self.env._("Open Receivables"))

    def _pan_sheet_payable(self):
        return self._pan_open("liability_payable", -1, self.env._("Open Payables"))

    def _pan_open(self, kind, sign, title):
        _ = self.env._
        items = self.env["account.move.line"]._pan_open_items(
            self.company_ids, self.date_to, SQL("a.account_type = %s", kind)
        )
        per_account = defaultdict(float)
        per_partner = defaultdict(list)
        for item in items:
            per_account[item["account_id"]] += sign * item["open"]
            if not self._pan_zero(item["open"]):
                per_partner[item["partner_id"]].append(item)
        partners = self.env["res.partner"].sudo().browse(filter(None, per_partner))
        names = {partner.id: partner.display_name for partner in partners}
        names[None] = _("No contact")
        moves = self._pan_move_names(items)

        def ages(chosen):
            sums = [0.0] * (len(AGES) + 1)
            for item in chosen:
                late = (self.date_to - item["date_due"]).days
                sums[sum(late > age for age in AGES)] += sign * item["open"]
            return sums

        rows = []
        for key in sorted(per_partner, key=lambda key: (names[key].lower(), key or 0)):
            sums = ages(per_partner[key])
            kind_of_row = "subtotal" if self.show_items else "line"
            rows.append((kind_of_row, [names[key], None, None, sum(sums), *sums]))
            if self.show_items:
                rows += [
                    (
                        "item",
                        [
                            moves[item["move_id"]],
                            item["date"],
                            item["date_due"],
                            sign * item["open"],
                            *ages([item]),
                        ],
                    )
                    for item in per_partner[key]
                ]
        sums = ages(item for chosen in per_partner.values() for item in chosen)
        rows.append(("total", [_("Total"), None, None, sum(sums), *sums]))
        blocks = [
            {
                "title": "",
                "columns": [
                    (_("Contact"), "text"),
                    (_("Date"), "date"),
                    (_("Due Date"), "date"),
                    (_("Open"), "money"),
                    (_("Not Due"), "money"),
                    ("1 - 30", "money"),
                    ("31 - 60", "money"),
                    ("61 - 90", "money"),
                    ("> 90", "money"),
                ],
                "rows": rows,
            },
            self._pan_against_accounts(per_account, sign),
        ]
        return {"name": title, "title": title, "blocks": blocks}

    def _pan_move_names(self, items):
        ids = {item["move_id"] for item in items}
        moves = self.env["account.move"].sudo().browse(ids)
        return {
            move.id: " ".join(filter(None, (move.name, move.ref))) for move in moves
        }

    def _pan_account_totals(self, accounts):
        rows = self._pan_rows(
            """SELECT account_id, SUM(balance) AS balance FROM account_move_line
                WHERE parent_state = 'posted' AND company_id IN %(companies)s
                  AND date <= %(end)s AND account_id IN %(accounts)s
             GROUP BY account_id""",
            accounts=tuple(accounts) or (0,),
        )
        return {row["account_id"]: row["balance"] for row in rows}

    def _pan_against_accounts(self, per_account, sign=1):
        """The list against the balance of each account"""
        _ = self.env._
        balances = self._pan_account_totals(per_account)
        rows, sums = [], [0.0, 0.0, 0.0]
        for account, name in self._pan_accounts(per_account):
            listed = per_account[account.id]
            balance = sign * balances.get(account.id, 0.0)
            cells = [listed, balance, balance - listed]
            sums = [a + b for a, b in zip(sums, cells, strict=True)]
            alert = not self._pan_zero(cells[2])
            rows.append(("alert" if alert else "line", [name, *cells]))
        rows.append((self._pan_difference(sums[2]), [_("Total"), *sums]))
        return {
            "title": _("Balance of the Accounts"),
            "columns": [
                (_("Account"), "text"),
                (_("Specified"), "money"),
                (_("Balance"), "money"),
                (_("Difference"), "money"),
            ],
            "rows": rows,
        }

    # --- Specification of an account ------------------------------------------------------------

    def _pan_sheet_specification(self):
        """The accounts that were chosen, else what is on the balance sheet next to the
        bank, the fixed assets, the contacts, the taxes and the equity."""
        _ = self.env._
        accounts = self.account_ids.sudo()
        if not accounts:
            accounts = self._pan_specified()
        blocks, per_account = [], {}
        for account, name in self._pan_accounts(accounts.ids):
            block, total = (
                self._pan_specify_items(account)
                if account.reconcile
                else self._pan_specify_groups(account)
            )
            per_account[account.id] = total
            blocks.append({"title": name, **block})
        if not blocks and self.report == "all":
            return None
        blocks.append(self._pan_against_accounts(per_account))
        title = _("Specification of Accounts")
        return {"name": _("Specification"), "title": title, "blocks": blocks}

    def _pan_specified(self):
        rows = self._pan_rows(
            """SELECT l.account_id
                 FROM account_move_line l JOIN account_account a ON a.id = l.account_id
                WHERE l.parent_state = 'posted' AND l.company_id IN %(companies)s
                  AND l.date <= %(end)s AND a.account_type IN %(types)s
             GROUP BY l.account_id
               HAVING SUM(l.balance) != 0 AND BOOL_AND(l.tax_line_id IS NULL)""",
            types=SPECIFIED,
        )
        return self.env["account.account"].sudo().browse(r["account_id"] for r in rows)

    def _pan_specify_items(self, account):
        """The open items of an account of which the items are matched"""
        _ = self.env._
        items = self.env["account.move.line"]._pan_open_items(
            self.company_ids, self.date_to, SQL("a.id = %s", account.id)
        )
        total = sum(item["open"] for item in items)
        items = [item for item in items if not self._pan_zero(item["open"])]
        moves = self._pan_move_names(items)
        lines = {
            line.id: line
            for line in self.env["account.move.line"]
            .sudo()
            .browse(item["id"] for item in items)
        }
        rows = [
            (
                "line",
                [
                    item["date"],
                    moves[item["move_id"]],
                    lines[item["id"]].partner_id.display_name or "",
                    lines[item["id"]].name,
                    item["balance"],
                    item["open"],
                ],
            )
            for item in items
        ]
        rows.append(("total", [None, _("Total"), None, None, None, total]))
        return {
            "columns": [
                (_("Date"), "date"),
                (_("Journal Entry"), "text"),
                (_("Contact"), "text"),
                (_("Label"), "text"),
                (_("Amount"), "money"),
                (_("Open"), "money"),
            ],
            "rows": rows,
        }, total

    def _pan_specify_groups(self, account):
        """Per invoice that is spread, else per contact, else per label"""
        _ = self.env._
        origins = self._pan_origins(account)
        items = self._pan_rows(
            """SELECT l.move_id, l.partner_id, l.name, l.balance, l.date < %(start)s AS old
                 FROM account_move_line l
                WHERE l.parent_state = 'posted' AND l.company_id IN %(companies)s
                  AND l.date <= %(end)s AND l.account_id = %(account)s
             ORDER BY l.date, l.id""",
            account=account.id,
        )
        groups = defaultdict(lambda: [0.0, 0.0])
        for item in items:
            key = origins.get(item["move_id"]) or item["partner_id"] or item["name"]
            kind = (
                "move"
                if item["move_id"] in origins
                else ("partner" if item["partner_id"] else "label")
            )
            groups[kind, key][0 if item["old"] else 1] += item["balance"]
        rows, sums = [], [0.0, 0.0, 0.0]
        for (kind, key), (opening, movement) in groups.items():
            name = key or _("No label")
            if kind == "move":
                name = self.env["account.move"].sudo().browse(key).display_name
            elif kind == "partner":
                name = self.env["res.partner"].sudo().browse(key).display_name
            cells = [opening, movement, opening + movement]
            sums = [a + b for a, b in zip(sums, cells, strict=True)]
            if any(not self._pan_zero(value) for value in cells):
                rows.append(("line", [name, *cells]))
        rows.append(("total", [_("Total"), *sums]))
        return {
            "columns": [
                (_("Description"), "text"),
                (_("Opening"), "money"),
                (_("Movement"), "money"),
                (_("Closing"), "money"),
            ],
            "rows": rows,
        }, sums[2]

    def _pan_origins(self, account):
        """{entry: the invoice it spreads}, when it spreads only one"""
        if "pan.deferral.line" not in self.env:
            return {}
        lines = (
            self.env["pan.deferral.line"]
            .sudo()
            .search(
                [
                    ("deferred_account_id", "=", account.id),
                    ("company_id", "in", self.company_ids.ids),
                ]
            )
        )
        found = defaultdict(set)
        for line in lines:
            found[line.origin_move_id.id].add(line.origin_move_id.id)
            if line.move_id:
                found[line.move_id.id].add(line.origin_move_id.id)
        return {key: min(value) for key, value in found.items() if len(value) == 1}
