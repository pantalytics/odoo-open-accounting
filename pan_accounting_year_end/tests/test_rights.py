# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged

from .common import YearEndCommon


@tagged("post_install", "-at_install")
class TestRights(YearEndCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.users = {
            name: cls.env["res.users"].create(
                {
                    "name": name,
                    "login": f"pan_{name}",
                    "group_ids": [Command.set(cls.env.ref(group).ids)],
                    "company_id": cls.company.id,
                    "company_ids": [Command.set(cls.company.ids)],
                }
            )
            for name, group in (
                ("invoicing", "account.group_account_invoice"),
                ("reader", "account.group_account_readonly"),
                ("bookkeeper", "account.group_account_user"),
                ("administrator", "account.group_account_manager"),
            )
        }

    def test_closing(self):
        closing = self.closing()
        with self.assertRaises(AccessError):
            closing.with_user(self.users["invoicing"]).read(["state"])
        reader = closing.with_user(self.users["reader"])
        self.assertTrue(reader.check_ids.mapped("status"))
        for step in ("action_review", "action_close"):
            with self.assertRaises(AccessError):
                getattr(reader, step)()
        with self.assertRaises(AccessError):
            reader.check_ids[0].action_reviewed()
        keeper = closing.with_user(self.users["bookkeeper"])
        keeper.check_ids[0].action_reviewed()
        keeper.action_review()
        with self.assertRaises(AccessError):
            keeper._pan_close(True, True)
        with self.assertRaises(AccessError):
            self.env["pan.closing.close"].with_user(keeper.env.user).create(
                {"closing_id": closing.id}
            )
        boss = closing.with_user(self.users["administrator"])
        self.env["pan.closing.close"].with_user(boss.env.user).create(
            {"closing_id": closing.id}
        ).action_close()
        self.assertEqual(closing.state, "closed")
        self.assertEqual(closing.closed_by_id, self.users["administrator"])
        with self.assertRaises(AccessError):
            keeper.action_reopen()
        boss._pan_reopen("test")

    def test_other_company(self):
        other = self.setup_other_company()["company"]
        closing = self.closing(company_id=other.id)
        for user in self.users.values():
            with self.assertRaises(AccessError):
                closing.with_user(user).read(["state"])
        boss = self.users["administrator"]
        for wizard in ("pan.closing.close", "pan.closing.reopen"):
            with self.assertRaises(AccessError):
                self.env[wizard].with_user(boss).create(
                    {"closing_id": closing.id, "reason": "x"}
                    if wizard.endswith("reopen")
                    else {"closing_id": closing.id}
                )
        report = self.env["pan.year.report"].with_user(self.users["reader"])
        with self.assertRaises(AccessError):
            report.create({"report": "equity", "company_ids": [Command.set(other.ids)]})

    def test_own_default(self):
        """What the buttons write does not come from a default either"""
        keeper = self.users["bookkeeper"]
        Closing = self.env["pan.closing"].with_user(keeper)
        for call in (
            lambda: Closing.with_context(default_state="closed").create({}),
            lambda: (
                self.closing()
                .with_user(keeper)
                .check_ids.with_context(default_code="x")
                .create({"name": "x"})
            ),
        ):
            with self.assertRaises(UserError):
                call()

    def test_reports(self):
        for name, allowed in (("invoicing", False), ("reader", True)):
            report = self.report("trial_balance").with_user(self.users[name])
            if allowed:
                self.assertTrue(report._pan_sheets())
            else:
                with self.assertRaises(AccessError):
                    report.sudo(False)._pan_sheets()

    def test_due(self):
        Due = self.env["pan.return.due"]
        self.assertFalse(Due.with_user(self.users["invoicing"])._pan_fill())
        Due.with_user(self.users["reader"]).action_list()
