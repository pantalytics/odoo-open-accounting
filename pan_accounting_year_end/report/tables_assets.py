# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from collections import defaultdict

from odoo import models

PARTS = (
    "opening",
    "additions",
    "revaluation",
    "disposals",
    "depreciation",
    "closing",
)


class PanYearReport(models.TransientModel):
    _inherit = "pan.year.report"

    def _pan_sheet_assets(self):
        """What the assets say, per asset profile, against what the accounts say. The
        difference of an account is the sum of the differences per asset and of the items
        without an asset, so that it can be named."""
        _ = self.env._
        assets = (
            self.env["account.asset"]
            .sudo()
            .with_context(active_test=False)
            .search(
                [
                    ("company_id", "in", self.company_ids.ids),
                    ("date_start", "<=", self.date_to),
                ]
            )
        )
        if not assets and self.report == "all":
            return None
        cost, spent = self._pan_asset_register(assets.filtered(self._pan_in_use))
        blocks = [
            self._pan_asset_block(_("Cost"), assets, cost),
            self._pan_asset_block(_("Accumulated Depreciation"), assets, spent),
            self._pan_asset_values(assets, cost, spent),
            *self._pan_asset_accounts(assets, cost, spent),
        ]
        return {
            "name": _("Fixed Assets"),
            "title": _("Movements of Fixed Assets"),
            "blocks": blocks,
        }

    def _pan_in_use(self, asset):
        return asset.state != "draft"

    def _pan_asset_register(self, assets):
        """({asset: parts of the cost}, {asset: parts of the depreciation})"""
        spent_before, spent_now = defaultdict(float), defaultdict(float)
        for line in assets.depreciation_line_ids:
            if line.type != "depreciate" or line.line_date > self.date_to:
                continue
            if line.init_entry or line.move_id.state == "posted":
                old = line.line_date < self.date_from
                (spent_before if old else spent_now)[line.asset_id] += line.amount
        # What pan_accounting_asset_change adds to the value of an asset is an asset of its
        # own. Nobody bought it.
        revalued = "pan_increase_of_id" in assets._fields
        cost, spent = {}, {}
        for asset in assets:
            gone = asset.state == "removed" and asset.date_remove
            if gone and gone < self.date_from:
                continue
            now = gone and gone <= self.date_to
            value = asset.purchase_value
            old = asset.date_start < self.date_from
            bought = not (revalued and asset.pan_increase_of_id)
            total = spent_before[asset] + spent_now[asset]
            cost[asset] = {
                "opening": value if old else 0.0,
                "additions": value if bought and not old else 0.0,
                "revaluation": 0.0 if bought or old else value,
                "disposals": -value if now else 0.0,
                "depreciation": 0.0,
                "closing": 0.0 if now else value,
            }
            spent[asset] = {
                "opening": spent_before[asset],
                "additions": 0.0,
                "revaluation": 0.0,
                "disposals": -total if now else 0.0,
                "depreciation": spent_now[asset],
                "closing": 0.0 if now else total,
            }
        return cost, spent

    def _pan_per_profile(self, assets, amounts, parts):
        """Rows per profile, and per asset when asked"""
        rows, everything = [], dict.fromkeys(parts, 0.0)
        profiles = assets.profile_id.sorted(lambda profile: (profile.name, profile.id))
        for profile in profiles:
            chosen = [
                asset
                for asset in assets.sorted(lambda a: (a.date_start, a.name, a.id))
                if asset.profile_id == profile and asset in amounts
            ]
            if not chosen:
                continue
            total = {part: sum(amounts[a][part] for a in chosen) for part in parts}
            for part in parts:
                everything[part] += total[part]
            kind = "subtotal" if self.show_items else "line"
            rows.append((kind, [profile.name, *total.values()]))
            if self.show_items:
                rows += [
                    (
                        "item",
                        [
                            " ".join(filter(None, (asset.code, asset.name))),
                            *(amounts[asset][part] for part in parts),
                        ],
                    )
                    for asset in chosen
                ]
        rows.append(("total", [self.env._("Total"), *everything.values()]))
        return rows

    def _pan_asset_block(self, title, assets, amounts):
        _ = self.env._
        depreciation = title == _("Accumulated Depreciation")
        without = {"additions", "revaluation"} if depreciation else {"depreciation"}
        if not any(amounts[asset]["revaluation"] for asset in amounts):
            without.add("revaluation")
        parts = [part for part in PARTS if part not in without]
        names = {
            "opening": _("Opening"),
            "additions": _("Additions"),
            "revaluation": _("Revaluation"),
            "disposals": _("Disposals"),
            "depreciation": _("Depreciation"),
            "closing": _("Closing"),
        }
        return {
            "title": title,
            "columns": [
                (_("Asset Profile"), "text"),
                *((names[part], "money") for part in parts),
            ],
            "rows": self._pan_per_profile(assets, amounts, parts),
        }

    def _pan_asset_values(self, assets, cost, spent):
        _ = self.env._
        values = {
            asset: {
                "opening": cost[asset]["opening"] - spent[asset]["opening"],
                "closing": cost[asset]["closing"] - spent[asset]["closing"],
            }
            for asset in cost
        }
        return {
            "title": _("Book Value"),
            "columns": [
                (_("Asset Profile"), "text"),
                (_("Opening"), "money"),
                (_("Closing"), "money"),
            ],
            "rows": self._pan_per_profile(assets, values, ("opening", "closing")),
        }

    def _pan_asset_accounts(self, assets, cost, spent):
        _ = self.env._
        # What the accounts should have: the cost on one, the depreciation on the other,
        # which can be the same account
        listed = defaultdict(float)
        for asset in assets:
            profile = asset.profile_id
            listed[profile.account_asset_id.id, asset.id] += (
                cost[asset]["closing"] if asset in cost else 0.0
            )
            listed[profile.account_depreciation_id.id, asset.id] -= (
                spent[asset]["closing"] if asset in spent else 0.0
            )
        accounts = {account for account, _asset in listed}
        per_account = dict.fromkeys(accounts, 0.0)
        for (account, _asset), amount in listed.items():
            per_account[account] += amount
        blocks = [self._pan_against_accounts(per_account)]
        booked = self._pan_rows(
            """SELECT account_id, asset_id,
                      COALESCE(SUM(balance) FILTER (WHERE parent_state = 'posted'), 0)
                          AS balance,
                      BOOL_OR(parent_state = 'draft') AS draft,
                      BOOL_OR(parent_state = 'posted') AS posted
                 FROM account_move_line
                WHERE company_id IN %(companies)s AND date <= %(end)s
                  AND account_id IN %(accounts)s AND parent_state IN ('draft', 'posted')
             GROUP BY account_id, asset_id""",
            accounts=tuple(accounts) or (0,),
        )
        found = {(row["account_id"], row["asset_id"]): row for row in booked}
        by_id = {asset.id: asset for asset in assets}
        names = {account.id: name for account, name in self._pan_accounts(accounts)}
        rows = []
        for key in sorted(
            {*listed, *found}, key=lambda k: (names.get(k[0], ""), k[1] or 0)
        ):
            account, asset_id = key
            row = found.get(key) or {"balance": 0.0, "draft": False, "posted": False}
            amount = row["balance"] - listed.get(key, 0.0)
            if self._pan_zero(amount):
                continue
            asset = by_id.get(asset_id)
            if not asset_id:
                name, reason = "", _("Entries without an asset")
            elif not asset:
                name = self.env["account.asset"].sudo().browse(asset_id).display_name
                reason = _("Asset of another date or company")
            else:
                name = asset.display_name
                if asset.state == "draft":
                    reason = _("Draft asset")
                elif row["draft"]:
                    reason = _("Draft entry")
                elif not row["posted"]:
                    reason = _("No entry with this asset")
                elif asset.state == "removed" and asset.salvage_value:
                    reason = _("Salvage value still on the account")
                else:
                    reason = _("Other date or amount")
            rows.append(("line", [names[account], reason, name, amount]))
        if rows:
            total = sum(row[1][3] for row in rows)
            rows.append(("total", [_("Total"), None, None, total]))
            blocks.append(
                {
                    "title": _("Differences"),
                    "columns": [
                        (_("Account"), "text"),
                        (_("Reason"), "text"),
                        (_("Asset"), "text"),
                        (_("Amount"), "money"),
                    ],
                    "rows": rows,
                }
            )
        return blocks
