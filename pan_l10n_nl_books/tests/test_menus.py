# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""The Dutch returns are for who files in the Netherlands, and read-only only reads."""

from datetime import date

from lxml import etree

from odoo import Command
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import Form, HttpCase, new_test_user, tagged

from .common import DutchBooksCommon

RETURNS = "pan_l10n_nl_books.menu_dutch_vat_return"
FILES = "pan_l10n_nl_books.menu_dutch_audit_file"


@tagged("post_install", "-at_install")
class TestDutchMenus(DutchBooksCommon, HttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.abroad = cls.env["res.company"].create(
            {
                "name": "Elsewhere GmbH",
                "country_id": cls.env.ref("base.de").id,
                "currency_id": cls.env.ref("base.EUR").id,
            }
        )
        cls.env.user.company_ids |= cls.abroad
        cls.period = {"from_date": date(2026, 1, 1), "to_date": date(2026, 3, 31)}

    def person(self, group, companies=None):
        companies = companies or self.company
        return new_test_user(
            self.env,
            login=f"dutch_menu_{group}",
            password=f"dutch_menu_{group}",
            groups=f"base.group_user,account.group_account_{group}",
            company_id=companies[0].id,
            company_ids=[Command.set(companies.ids)],
        )

    def names(self, user, companies):
        """{menu: its name} of what this user sees with these companies selected"""
        env = self.env(user=user, context={"allowed_company_ids": companies.ids})
        menus = env["ir.ui.menu"].load_web_menus(False)
        listed = {child for menu in menus.values() for child in menu["children"]}
        found = {}
        for xmlid in RETURNS, FILES:
            menu = self.env.ref(xmlid)
            self.assertEqual(menu.id in menus, menu.id in listed)
            if menu.id in menus:
                found[xmlid] = menus[menu.id]["name"]
        self.assertTrue(
            all(
                menu["children"] or menu["actionID"]
                for number, menu in menus.items()
                if number != "root"
            ),
            "a heading with nothing in it",
        )
        return found

    def test_only_for_who_files_there(self):
        user = self.person("user", self.company | self.abroad)
        own = self.names(user, self.company)
        self.assertEqual(
            own, {RETURNS: "VAT returns and ICP", FILES: "XAF audit files"}
        )
        self.assertFalse(self.names(user, self.abroad))
        # and with the country next to those of another one
        both = self.names(user, self.abroad | self.company)
        self.assertEqual(both[RETURNS], "VAT returns and ICP (NL)")
        # the choice of now counts, not the one of the page before
        self.assertEqual(self.names(user, self.company), own)

    def test_who_still_has_one(self):
        """A company that moved keeps what it filed"""
        user = self.person("user", self.company | self.abroad)
        nl, de = self.env.ref("base.nl"), self.env.ref("base.de")
        self.env["l10n.nl.vat.statement"].create(
            {**self.period, "company_id": self.company.id}
        )
        self.company.account_fiscal_country_id = de
        self.assertEqual(
            self.names(user, self.company), {RETURNS: "VAT returns and ICP (NL)"}
        )
        self.env["l10n.nl.vat.statement"].search([]).unlink()
        self.assertFalse(self.names(user, self.company))
        self.company.account_fiscal_country_id = nl
        self.assertEqual(len(self.names(user, self.company)), 2)

    def test_companies_of_the_cookie(self):
        user = self.person("user", self.company | self.abroad)
        self.authenticate(user.login, user.login)
        menu = self.env.ref(RETURNS)
        for companies, shown in (
            (self.company, True),
            (self.abroad, False),
            (self.company | self.abroad, True),
        ):
            self.opener.cookies.set("cids", "-".join(map(str, companies.ids)))
            menus = self.url_open("/web/webclient/load_menus").json()
            self.assertEqual(str(menu.id) in menus, shown, companies.mapped("name"))

    def test_no_return_for_a_company_abroad(self):
        Statement = self.env["l10n.nl.vat.statement"]
        with self.assertRaisesRegex(ValidationError, "files no Dutch VAT return"):
            Statement.create({**self.period, "company_id": self.abroad.id})
        # New, with only that company selected
        abroad = Statement.with_context(allowed_company_ids=self.abroad.ids)
        with self.assertRaisesRegex(UserError, "files no Dutch VAT return"):
            Form(abroad)
        # with both, the return is of the Dutch one
        both = Statement.with_context(
            allowed_company_ids=(self.abroad | self.company).ids
        )
        form = Form(both)
        self.assertEqual(form.company_id, self.company)
        self.assertIn(self.company.name, form.name)

    def test_company_abroad_with_a_dutch_number(self):
        self.env["account.fiscal.position"].create(
            {
                "name": "Netherlands",
                "company_id": self.abroad.id,
                "country_id": self.env.ref("base.nl").id,
                "foreign_vat": "NL000099998B57",
            }
        )
        user = self.person("user", self.abroad)
        self.assertEqual(len(self.names(user, self.abroad)), 2)
        statement = (
            self.env["l10n.nl.vat.statement"]
            .with_company(self.abroad)
            .create({**self.period, "company_id": self.abroad.id})
        )
        statement.statement_update()
        self.assertTrue(statement.line_ids)

    def test_read_only(self):
        self._book_quarter()
        statement = self.env["l10n.nl.vat.statement"].create(self.period)
        statement.statement_update()
        file = self.env["xaf.auditfile.export"].create(
            {"date_start": date(2026, 1, 1), "date_end": date(2026, 3, 31)}
        )
        reader = self.person("readonly")
        self.assertEqual(len(self.names(reader, self.company)), 2)
        self.env.flush_all()
        self.env.invalidate_all()
        for record, reads in (
            (statement, {"view_base_lines", "view_tax_lines", "pan_view_closing"}),
            (file, set()),
        ):
            mine = record.with_user(reader)
            arch = mine.get_view(view_type="form")["arch"]
            buttons = set(etree.fromstring(arch).xpath("//button/@name"))
            self.assertLessEqual(buttons, reads)
            Form(mine)
            for change in (
                lambda mine=mine: mine.write({"name": "x"}),
                lambda mine=mine: mine.unlink(),
                lambda mine=mine: mine.create({}),
            ):
                with self.assertRaises(AccessError):
                    change()
        mine = statement.with_user(reader)
        self.assertEqual(mine.btw_total, statement.btw_total)
        self.assertEqual(mine.pan_icp_total, statement.pan_icp_total)
        self.assertTrue(mine.pan_icp_line_ids)
        for method in "statement_update", "post", "pan_icp_update", "pan_confirm_post":
            with self.subTest(method=method), self.assertRaises(AccessError):
                getattr(mine, method)()
        # and who does the books has them all
        arch = statement.with_user(self.person("user")).get_view(view_type="form")[
            "arch"
        ]
        for name in "statement_update", "pan_confirm_post", "reset", "pan_icp_update":
            self.assertIn(f'name="{name}"', arch)
