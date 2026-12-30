# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""Assets: sold or scrapped, and what was posted by mistake."""

from datetime import date

from odoo.exceptions import UserError
from odoo.tests import tagged

from .test_depreciation import AssetCommon


@tagged("post_install", "-at_install")
class TestAssetUndo(AssetCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.manager = cls.user_of(cls.company, "manager")
        cls.gain = cls.company_data["default_account_revenue"]
        cls.loss = cls.company_data["default_account_expense"].copy()
        cls.journal = cls.profile.journal_id

    def remove(self, asset, **vals):
        action = asset.remove()
        wizard = (
            self.env["account.asset.remove"]
            .with_context(**action["context"])
            .create(
                {
                    "date_remove": date(2025, 4, 1),
                    "posting_regime": "gain_loss_on_sale",
                    "account_plus_value_id": self.gain.id,
                    "account_min_value_id": self.loss.id,
                    "account_sale_id": self.gain.id,
                    **vals,
                }
            )
        )
        return self.env["account.move"].search(wizard.remove()["domain"])

    def undo(self, line):
        """The button, and the dialog when there is one"""
        action = line.with_user(self.manager).unlink_move()
        if isinstance(action, dict):
            wizard = self.env[action["res_model"]].with_user(self.manager)
            wizard = wizard.with_context(**action["context"])
            wizard.create({"date_reversal": date(2025, 6, 1)}).reverse_move()

    def balance(self, account):
        lines = self.env["account.move.line"].search(
            [("account_id", "=", account.id), ("parent_state", "=", "posted")]
        )
        return sum(lines.mapped("balance"))

    def removal(self, asset):
        return asset.depreciation_line_ids.filtered(lambda ln: ln.type == "remove")

    # What is left of the value ----------------------------------------------------

    def test_salvage_value_goes_too(self):
        """Bought for 1200, 200 of it salvage value: all 1200 leaves the account"""
        for value, sale in ((1200.0, 0.0), (1200.0, 1100.0), (-1200.0, 0.0)):
            sign = 1 if value > 0 else -1
            lines = self.board(
                date(2025, 1, 1), years=1, value=value, salvage_value=sign * 200.0
            )
            asset = lines.asset_id
            asset.validate()
            lines[:3].create_move()
            gone = asset.value_depreciated
            left = value - gone
            move = self.remove(asset, sale_value=sale)
            total = dict.fromkeys(move.line_ids.account_id, 0.0)
            for line in move.line_ids:
                total[line.account_id] += line.balance
            self.assertAlmostEqual(total[self.profile.account_asset_id], -value)
            self.assertAlmostEqual(total[self.profile.account_depreciation_id], gone)
            result = self.gain if sale > left else self.loss
            self.assertAlmostEqual(total[result], left)

    def test_removed_once(self):
        """In a second tab"""
        day = date(2025, 1, 15)
        self.remove(self.asset, date_remove=day)
        with self.assertRaisesRegex(UserError, "removed already"):
            self.remove(self.asset, date_remove=day)
        self.assertEqual(len(self.removal(self.asset)), 1)

    # Undo ---------------------------------------------------------------------------

    def _goes_on(self):
        """Used again: the rest of the value is depreciated"""
        self.assertFalse(self.removal(self.asset))
        self.assertFalse(self.asset.date_remove)
        self.assertEqual(self.asset.state, "open")
        lines = self.asset.depreciation_line_ids.filtered(
            lambda ln: ln.type == "depreciate"
        )
        self.assertAlmostEqual(sum(lines.mapped("amount")), 1200.0)

    def test_undo_a_removal_in_draft(self):
        for trail in (False, True):
            self.company.restrictive_audit_trail = trail
            move = self.remove(self.asset, date_remove=date(2025, 1, 15))
            self.undo(self.removal(self.asset))
            self.assertFalse(move.exists())
            self._goes_on()

    def test_undo_a_posted_removal(self):
        """With the audit trail an entry is reversed, as it cannot be deleted"""
        for trail in (False, True):
            self.company.restrictive_audit_trail = trail
            move = self.remove(self.asset, date_remove=date(2025, 1, 15))
            move.action_post()
            self.undo(self.removal(self.asset))
            self.assertEqual(bool(move.exists()), trail)
            self.assertAlmostEqual(self.balance(self.profile.account_asset_id), 0.0)
            self._goes_on()

    def test_undo_a_depreciation(self):
        for trail, allow in ((False, False), (True, False), (False, True)):
            self.company.restrictive_audit_trail = trail
            self.profile.allow_reversal = allow
            line = self.lines[0]
            line.create_move()
            self.assertAlmostEqual(self.asset.value_residual, 1100.0)
            self.undo(line)
            self.assertFalse(line.move_id)
            self.assertAlmostEqual(self.asset.value_residual, 1200.0)
            self.assertAlmostEqual(
                self.balance(self.profile.account_depreciation_id), 0.0
            )
