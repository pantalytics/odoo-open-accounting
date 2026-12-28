# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""Who may do what, and what nobody may do."""

from psycopg2 import IntegrityError

from odoo.exceptions import AccessError, UserError
from odoo.tests import new_test_user, tagged
from odoo.tools import mute_logger

from .common import SALE, BelgianBooksCommon


@tagged("post_install", "-at_install")
class TestAccess(BelgianBooksCommon):
    def _user(self, group, company=None):
        company = company or self.company
        return new_test_user(
            self.env,
            f"user_{group}",
            f"account.group_account_{group}",
            company_id=company.id,
            company_ids=[(6, 0, company.ids)],
        )

    def test_bookkeeper_and_administrator(self):
        self._quarter()
        for group in "user", "manager":
            vat_return = self.Return.with_user(self._user(group)).create(
                {"company_id": self.company.id, "year": 2026, "period": "1q"}
            )
            self.assertTrue(vat_return.amount_to_pay)
            vat_return._close()
            vat_return.action_draft()
            vat_return.unlink()

    def test_auditor_reads(self):
        self._quarter()
        vat_return = self._make()
        mine = vat_return.with_user(self._user("readonly"))
        self.assertTrue(mine.amount_to_pay)
        self.assertFalse(mine.warnings)
        self.assertTrue(mine.line_ids.filtered("grid")[0].action_open_entries())
        for method in (
            "action_update",
            "action_close",
            "action_file",
            "action_draft",
            "action_correct",
            "action_not_filed",
            "action_check_xml",
        ):
            with self.subTest(method=method), self.assertRaises(AccessError):
                getattr(mine, method)()
        with self.assertRaises(AccessError):
            self.env["pan.l10n.be.vat.confirm"].with_user(mine.env.user).create(
                {"return_id": vat_return.id}
            )

    def test_invoicing_user_sees_nothing(self):
        vat_return = self._make()
        with self.assertRaises(AccessError):
            vat_return.with_user(self._user("invoice")).read(["name"])

    def test_other_company(self):
        other = self.setup_other_company(name="Second BV")["company"]
        vat_return = self._make()
        stranger = self._user("manager", other)
        self.assertFalse(self.Return.with_user(stranger).search([]))
        self.assertFalse(vat_return.line_ids.with_user(stranger).search([]))
        with self.assertRaises(AccessError):
            vat_return.with_user(stranger).action_update()
        with self.assertRaises(AccessError):
            self.env["pan.l10n.be.vat.confirm"].with_user(stranger).create(
                {"return_id": vat_return.id}
            )

    def test_nobody_types_amounts(self):
        self._quarter()
        vat_return = self._make().with_user(self._user("manager"))
        with self.assertRaises(UserError):
            vat_return.line_ids[1].write({"amount": 5})
        with self.assertRaises(UserError):
            vat_return.write({"line_ids": [(5,)]})
        with self.assertRaises(UserError):
            vat_return.write({"state": "filed"})
        with self.assertRaises(UserError):
            vat_return.create({"year": 2027, "period": "1q", "state": "filed"})
        for name in "closing_move_id", "replaces_id", "state":
            with self.assertRaises(UserError):
                vat_return.with_context(**{f"default_{name}": 1}).create(
                    {"year": 2027, "period": "1q"}
                )
        for change in (
            {"closing_move_id": False},
            {"deadline": "2030-01-01"},
            {"date_to": "2026-02-28"},
            {"name": "2026/Q9"},
        ):
            with self.assertRaises(UserError):
                vat_return.write(change)

    def test_nobody_puts_an_entry_on_a_return(self):
        vat_return = self._make()
        invoice = self._book("out_invoice", [(1000, SALE[21])])
        mine = invoice.with_user(self._user("invoice"))
        for value in vat_return.id, False:
            with self.assertRaises(UserError):
                mine.write({"pan_be_vat_return_id": value})
        with self.assertRaises(UserError):
            mine.create({"pan_be_vat_return_id": vat_return.id})
        with self.assertRaises(UserError):
            mine.with_context(default_pan_be_vat_return_id=vat_return.id).create({})
        # A default that a user keeps
        self.env["ir.default"].with_user(mine.env.user).create(
            {
                "field_id": self.env["ir.model.fields"]
                ._get("account.move", "pan_be_vat_return_id")
                .id,
                "user_id": mine.env.uid,
                "json_value": str(vat_return.id),
            }
        )
        with self.assertRaises(UserError):
            mine.create({})

    def test_two_people_make_the_same_return(self):
        """The constraint did not see the other one yet; the database does"""
        vat_return = self._make()
        with mute_logger("odoo.sql_db"), self.assertRaises(IntegrityError):
            self.env.cr.execute(
                """INSERT INTO pan_l10n_be_vat_return
                          (company_id, year, period, date_from, date_to, state)
                   SELECT company_id, year, period, date_from, date_to, state
                     FROM pan_l10n_be_vat_return WHERE id = %s""",
                [vat_return.id],
            )

    def test_report_and_languages(self):
        self._quarter()
        vat_return = self._make()
        self.env["res.lang"]._activate_lang("nl_BE")
        self.env["res.lang"]._activate_lang("fr_BE")
        for lang, words in (
            ("en_US", "VAT due to the State"),
            ("nl_BE", "Aan de Staat verschuldigde belasting"),
            ("fr_BE", "Marchandises, matières premières et matières auxiliaires"),
        ):
            html = (
                self.env["ir.actions.report"]
                .with_context(lang=lang)
                ._render_qweb_html(
                    "pan_l10n_be_books.report_vat_return", vat_return.ids
                )[0]
                .decode()
            )
            self.assertIn(vat_return.name, html)
            self.assertIn(words, html)
