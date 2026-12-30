# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""Every upgrade reaches every customer by itself: it may not stop, and it may not undo
what somebody did. And a first install in books that have been in use for years."""

from datetime import date

from odoo import Command
from odoo.tests import tagged
from odoo.tools.convert import convert_file

from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.addons.pan_accounting import post_init_hook, uninstall_hook
from odoo.addons.pan_accounting.models.arrange import ACTIONS, MENUS

NAME = "pan_accounting"


@tagged("post_install", "-at_install")
class TestUpgrade(AccountTestInvoicingCommon):
    def upgrade(self):
        self.env.flush_all()
        self.env.registry.clear_cache()
        manifest = self.env["ir.module.module"].get_module_info(NAME)
        for name in manifest["data"]:
            convert_file(self.env, NAME, name, {}, mode="update")
        self.env.flush_all()

    def ours(self, *models):
        return self.env["ir.model.data"].search(
            [("module", "=", NAME), ("model", "in", models)]
        )

    def test_nothing_changed(self):
        before = self.ours("mis.report", "ir.ui.menu").mapped("res_id")
        self.assertTrue(before)
        self.upgrade()
        self.assertEqual(self.ours("mis.report", "ir.ui.menu").mapped("res_id"), before)

    def test_each_record_deleted(self):
        """One at a time, as somebody does it, and then an upgrade."""
        names = (
            "mis.report.instance.period",
            "mis.report.instance",
            "mis.report.kpi",
            "mis.report",
            "mis.report.style",
            "ir.ui.menu",
            "ir.actions.act_window",
        )
        deleted = 0
        for data in self.ours(*names):
            with self.subTest(record=data.name), self.env.cr.savepoint() as savepoint:
                xmlid = data.complete_name
                record = self.env.ref(xmlid)
                if record._name == "mis.report":  # Odoo asks to delete these first
                    self.env["mis.report.instance"].search(
                        [("report_id", "=", record.id)]
                    ).unlink()
                record.unlink()
                self.upgrade()
                self.assertFalse(self.env.ref(xmlid, raise_if_not_found=False))
                deleted += 1
                savepoint.rollback()
                self.env.invalidate_all()
                self.env.registry.clear_cache()
        self.assertGreater(deleted, 40)

    def test_everything_deleted(self):
        """The reports and menus of ours, and the menus and actions of the OCA."""
        others = [row[0] for row in MENUS] + list(ACTIONS)
        self.ours("mis.report.instance").mapped(
            lambda data: self.env[data.model].browse(data.res_id).unlink()
        )
        for model in (
            "mis.report",
            "ir.ui.menu",
            "ir.actions.act_window",
            "ir.ui.view",
            "ir.model.access",
        ):
            for data in self.ours(model):
                self.env[model].browse(data.res_id).exists().unlink()
        self.env.ref("account_budget_oca.access_budget").unlink()
        for xmlid in others:
            if record := self.env.ref(xmlid, raise_if_not_found=False):
                record.unlink()
        self.upgrade()
        self.assertFalse(self.ours("mis.report", "mis.report.instance", "ir.ui.menu"))
        # screens and rights are the app's: those do come back
        self.assertTrue(self.ours("ir.ui.view") and self.ours("ir.model.access"))

    def test_uninstall_puts_the_menus_back(self):
        """A menu that hung under one of ours became an app of its own."""
        uninstall_hook(self.env)
        ours = self.env["ir.ui.menu"].browse(self.ours("ir.ui.menu").mapped("res_id"))
        children = self.env["ir.ui.menu"].with_context(active_test=False)
        left = children.search(
            [("id", "child_of", ours.ids), ("id", "not in", ours.ids)]
        )
        self.assertFalse(left.mapped("complete_name"))
        for xmlid, parent in (
            ("account_asset_menu", "account_asset_management.menu_finance_assets"),
            (
                "account_asset_compute_menu",
                "account_asset_management.menu_finance_assets",
            ),
        ):
            menu = self.env.ref(f"account_asset_management.{xmlid}")
            self.assertEqual(menu.parent_id, self.env.ref(parent))

    def test_own_changes_stay(self):
        report = self.env.ref("pan_accounting.mis_instance_bs")
        report.name = "Our balance sheet"
        self.upgrade()
        self.assertEqual(report.name, "Our balance sheet")

    def test_install_in_old_books(self):
        """Assets of the OCA in use, years of depreciation never booked, reminders sent."""
        company = self.company_data["company"]
        cron = self.env.ref("account_asset_management.ir_cron_assets_generator")
        cron.active = False
        account = self.company_data["default_account_assets"]
        profile = self.env["account.asset.profile"].create(
            {
                "name": "Old machines",
                "company_id": company.id,
                "account_asset_id": account.id,
                "account_depreciation_id": account.id,
                "account_expense_depreciation_id": self.company_data[
                    "default_account_expense"
                ].id,
                "journal_id": self.company_data["default_journal_misc"].id,
                "method_number": 5,
                "method_period": "year",
            }
        )
        asset = self.env["account.asset"].create(
            {
                "name": "Lathe",
                "profile_id": profile.id,
                "company_id": company.id,
                "purchase_value": 1000.0,
                "date_start": date(2019, 1, 1),
            }
        )
        asset.compute_depreciation_board()
        asset.validate()
        invoice = self.init_invoice(
            "out_invoice", invoice_date=date(2019, 3, 1), amounts=[80.0], post=True
        )
        self.env.flush_all()

        def count():
            return [
                self.env[model].sudo().search_count([])
                for model in ("mail.mail", "account.move", "credit.control.line")
            ]

        before = count()
        post_init_hook(self.env(su=True))
        post_init_hook(self.env(su=True))  # what is there already is no reason to stop
        self.assertFalse(cron.active, "the first night would book five years")
        jobs = self.env["ir.model.data"].search([("model", "=", "ir.cron")])
        ours = self.env["ir.cron"].browse(
            jobs.filtered(
                lambda job: (
                    job.module in ("mis_builder", "date_range")
                    or job.module.startswith("account_statement_import")
                )
            ).mapped("res_id")
        )
        for job in ours.filtered("active"):
            job.method_direct_trigger()
        self.assertEqual(count(), before)
        self.assertEqual(invoice.payment_state, "not_paid")
        self.assertEqual(asset.state, "open")
        # booked up to date by the bookkeeper: from now on by itself
        asset.depreciation_line_ids.filtered(
            lambda line: line.type == "depreciate"
        ).unlink()
        post_init_hook(self.env(su=True))
        self.assertTrue(cron.active)

    def test_install_without_the_job(self):
        self.env.ref("account_asset_management.ir_cron_assets_generator").unlink()
        self.env.ref("account_credit_control.credit_control_3_time").unlink()
        self.env["account.journal"].search([]).filtered(
            lambda journal: journal.type == "bank"
        ).write({"bank_account_id": False})
        post_init_hook(self.env(su=True))

    def test_second_company_reads_shared_levels(self):
        """The follow-up levels are shared. A bookkeeper of one company sees only its
        accounts on them, and can still work."""
        other = self.setup_other_company(name="Second")["company"]
        companies = self.company_data["company"] + other
        companies._pan_set_follow_up()
        user = self.env["res.users"].create(
            {
                "name": "Second",
                "login": "pan_second",
                "company_id": other.id,
                "company_ids": [Command.set(other.ids)],
                "group_ids": [
                    Command.link(self.env.ref("account.group_account_user").id),
                    Command.link(self.env.ref("base.group_user").id),
                ],
            }
        )
        env = self.env(user=user, context={"allowed_company_ids": other.ids})
        invoice = env["account.move"].create(
            {
                "move_type": "out_invoice",
                "partner_id": self.partner_a.id,
                "invoice_date": date(2024, 1, 1),
                "invoice_payment_term_id": False,
                "invoice_date_due": date(2024, 1, 1),
                "invoice_line_ids": [
                    Command.create({"name": "Work", "price_unit": 10, "tax_ids": []})
                ],
            }
        )
        invoice.action_post()
        run = env["credit.control.run"].create({"date": date(2024, 3, 1)})
        run.generate_credit_lines()
        self.assertEqual(run.line_ids.invoice_id, invoice)
        env.user.company_id.credit_policy_id.read()
        for xmlid in (
            "pan_accounting.mis_instance_bs",
            "pan_accounting.mis_instance_pl",
        ):
            env.ref(xmlid).with_context(
                mis_pivot_date=date(2024, 1, 31)
            )._compute_matrix()
        wizard = env["trial.balance.report.wizard"].create(
            {
                "company_id": other.id,
                "date_from": date(2024, 1, 1),
                "date_to": date(2024, 1, 31),
            }
        )
        values = env[
            "report.account_financial_report.trial_balance"
        ]._get_report_values(wizard.ids, wizard._prepare_report_data())
        self.assertTrue(values["trial_balance"])
