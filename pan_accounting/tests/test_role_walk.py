# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""Each menu of accounting, opened as each role: the list, the first record and the form of
a new one. A menu that somebody sees and may not open is a dead end."""

from datetime import date

from lxml import etree

from odoo import Command
from odoo.tests import new_test_user, tagged
from odoo.tools import mute_logger
from odoo.tools.safe_eval import safe_eval

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

ROLES = ("readonly", "invoice", "user")


def view_spec(arch, model, fields_of):
    """What the browser asks for: the fields of the view, and of the lines in it"""

    def read(node, model):
        spec = {}
        for child in node:
            if child.tag != "field":
                spec.update(read(child, model))
                continue
            field = fields_of.get(model, {}).get(child.get("name"))
            if not field:
                continue
            spec[child.get("name")] = {}
            if field["type"] == "many2one":
                spec[child.get("name")] = {"fields": {"display_name": {}}}
            elif field["type"] in ("one2many", "many2many"):
                lines = child.find("list")
                if lines is not None:
                    spec[child.get("name")] = {"fields": read(lines, field["relation"])}
        return spec

    return read(etree.fromstring(arch), model)


@tagged("post_install", "-at_install")
class TestRoleWalk(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        # the Dutch return only opens for a company that files there
        cls.company.account_fiscal_country_id = cls.env.ref("base.nl")
        for kind in ("out_invoice", "in_invoice"):
            cls.init_invoice(kind, cls.partner_a, amounts=[100], post=True)
        group = cls.env["account.asset.group"].create(
            {"name": "Vans", "company_id": cls.company.id}
        )
        cls.env["account.asset"].create(
            {
                "name": "Van",
                "purchase_value": 1200,
                "date_start": "2025-01-01",
                "profile_id": cls.env["account.asset.profile"]
                .create(
                    {
                        "name": "Vans",
                        "group_ids": [Command.set(group.ids)],
                        "journal_id": cls.company_data["default_journal_misc"].id,
                        **{
                            f"account_{name}_id": cls.company_data[
                                "default_account_assets"
                            ].id
                            for name in ("asset", "depreciation")
                        },
                        "account_expense_depreciation_id": cls.company_data[
                            "default_account_expense"
                        ].id,
                    }
                )
                .id,
            }
        )

    def person(self, role):
        return new_test_user(
            self.env,
            f"walk_{role}",
            f"base.group_user,account.group_account_{role}",
            company_id=self.company.id,
            company_ids=[Command.set(self.company.ids)],
        )

    def menus(self, user):
        """[(path, action)] of what the user sees under accounting"""
        menus = self.env["ir.ui.menu"].with_user(user).load_menus(False)
        found = []

        def walk(key, path):
            menu = menus[key]
            path = f"{path} / {menu['name']}"
            if menu["action_model"]:
                found.append((path, menu["action_model"], menu["action_id"]))
            for child in menu["children"]:
                walk(child, path)

        walk(self.env.ref("account.menu_finance").id, "")
        return found

    def open(self, user, action):
        env = self.env(user=user)
        context = {**user.context_get(), "allowed_company_ids": self.company.ids}
        if isinstance(action.get("context"), dict):
            context.update(action["context"])
        elif action.get("context"):
            context.update(
                safe_eval(
                    action["context"],
                    {
                        "uid": user.id,
                        "allowed_company_ids": self.company.ids,
                        "active_id": False,
                        "active_ids": [],
                        "active_model": False,
                    },
                )
            )
        Model = env[action["res_model"]].with_context(**context)
        views = action.get("views") or [
            (action.get("view_id") and action["view_id"][0], kind)
            for kind in action["view_mode"].split(",")
        ]
        kinds = {kind: view for view, kind in views}
        got = Model.get_views([(view, kind) for kind, view in kinds.items()])
        fields_of = {name: info["fields"] for name, info in got["models"].items()}
        records = Model.browse(action.get("res_id") or [])
        for kind in ("list", "kanban"):
            if kind not in kinds:
                continue
            domain = action.get("domain") or []
            if isinstance(domain, str):
                domain = safe_eval(
                    domain,
                    {
                        "uid": user.id,
                        "allowed_company_ids": self.company.ids,
                        "context_today": date.today,
                        "active_id": False,
                        "active_ids": [],
                    },
                )
            spec = view_spec(got["views"][kind]["arch"], Model._name, fields_of)
            found = Model.web_search_read(domain, spec, limit=80)["records"]
            records = Model.browse([row["id"] for row in found[:1]])
        if "form" in kinds or records:
            if "form" not in kinds:
                more = Model.get_views([(False, "form")])
                for name, info in more["models"].items():
                    fields_of.setdefault(name, {}).update(info["fields"])
                arch = more["views"]["form"]["arch"]
            else:
                arch = got["views"]["form"]["arch"]
            spec = view_spec(arch, Model._name, fields_of)
            if records:
                records.web_read(spec)
            elif Model.has_access("create"):
                Model.onchange({}, [], spec)

    def test_every_menu(self):
        for role in ROLES:
            user = self.person(role)
            for path, model, number in self.menus(user):
                if model not in ("ir.actions.act_window", "ir.actions.server"):
                    continue
                with self.subTest(role=role, menu=path):
                    with (
                        self.env.cr.savepoint() as savepoint,
                        mute_logger("odoo.addons.base.models.ir_rule"),
                    ):
                        action = self.env[model].with_user(user).browse(number)
                        if model == "ir.actions.server":
                            action = action.run() or {}
                        else:
                            action = action._get_action_dict()
                        if action.get("type") == "ir.actions.act_window":
                            self.open(user, action)
                        savepoint.rollback()

    def test_report_on_assets(self):
        user = self.person("readonly")
        report = (
            self.env["wiz.account.asset.report"]
            .with_user(user)
            .create({"date_from": "2025-01-01", "date_to": "2025-12-31"})
        )
        self.assertTrue(report.asset_group_id.name_search(""))
        self.assertTrue(report.xls_export())
