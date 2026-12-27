# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""A Dutch, a Belgian and a German company in one database. The first two close with the
return of their country, the third here. Amounts by SQL on the tax items."""

from datetime import date
from unittest import SkipTest
from unittest.mock import patch

from freezegun import freeze_time
from lxml import etree

from odoo import Command
from odoo.exceptions import UserError, ValidationError
from odoo.tests import Form, HttpCase, new_test_user, tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

Q1 = date(2026, 1, 1), date(2026, 3, 31)
Q2 = date(2026, 4, 1), date(2026, 6, 30)
DAY = date(2026, 2, 10)
TAXES = {
    # High and low on sales, high on purchases
    "NL": ("btw_21", "btw_9", "btw_21_buy"),
    "BE": ("attn_VAT-OUT-21-L", "attn_VAT-OUT-06-L", "attn_VAT-IN-V81-21"),
    "DE": ("tax_ust_19_skr03", "tax_ust_7_skr03", "tax_vst_19_skr03"),
}
VAT = {"NL": "NL000099998B57", "BE": "BE0477472701", "DE": "DE123456788"}
CHARTS = {"NL": "nl", "BE": "be_comp", "DE": "de_skr03"}


class CountriesCommon(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        installed = cls.env["ir.module.module"]._installed()
        needs = {"pan_l10n_nl_tax_closing", "pan_l10n_be_books", "l10n_de"}
        if missing := needs - set(installed):
            raise SkipTest(f"Needs {', '.join(sorted(missing))}")
        cls.Closing = cls.env["pan.tax.closing"]
        cls.Menu = cls.env["ir.ui.menu"]
        cls.nl, cls.be, cls.de = (cls.make_company(code) for code in ("NL", "BE", "DE"))
        cls.three = cls.nl | cls.be | cls.de
        cls.env.user.company_ids |= cls.three

    @classmethod
    def make_company(cls, code):
        company = cls.env["res.company"].create(
            {
                "name": f"Company {code}",
                "country_id": cls.env.ref(f"base.{code.lower()}").id,
                "currency_id": cls.env.ref("base.EUR").id,
                "vat": VAT[code],
                "street": "Street 1",
                "zip": "1000",
                "city": "City",
                "email": "books@example.com",
                "phone": "+32 2 555 12 12",
            }
        )
        cls.env.user.company_ids |= company
        cls.env["account.chart.template"].try_loading(
            CHARTS[code], company=company, install_demo=False
        )
        return company

    @classmethod
    def only(cls, *companies):
        """The environment of who selected these companies"""
        ids = [company.id for company in companies]
        return cls.env(context={**cls.env.context, "allowed_company_ids": ids})

    @classmethod
    def tax(cls, company, index):
        key = TAXES[company.account_fiscal_country_id.code][index]
        return cls.env["account.chart.template"].with_company(company.root_id).ref(key)

    @classmethod
    def book(cls, company, amount, tax, kind="out_invoice", day=DAY, country=None):
        partner = cls.env["res.partner"].create(
            {
                "name": "Partner",
                "country_id": (country or company.account_fiscal_country_id).id,
            }
        )
        move = (
            cls.env["account.move"]
            .with_company(company)
            .create(
                {
                    "move_type": kind,
                    "partner_id": partner.id,
                    "invoice_date": day,
                    "date": day,
                    "invoice_line_ids": [
                        Command.create(
                            {
                                "name": "Line",
                                "price_unit": amount,
                                "tax_ids": [Command.set(tax.ids)],
                            }
                        )
                    ],
                }
            )
        )
        move.action_post()
        return move

    @classmethod
    def quarter(cls, company, day=DAY):
        high, low, bought = (cls.tax(company, index) for index in range(3))
        cls.book(company, 1000, high, day=day)
        cls.book(company, 200, low, day=day)
        cls.book(company, 100, high, "out_refund", day=day)
        cls.book(company, 300, bought, "in_invoice", day=day)

    def sql(self, query, *params):
        self.env.flush_all()
        self.env.cr.execute(query, params)
        return self.env.cr.fetchall()

    def owed(self, company, period=Q1):
        """The tax items of a period less those of the One Stop Shop, turned around"""
        oss = self.env.ref("l10n_eu_oss.tag_oss", raise_if_not_found=False)
        [(amount,)] = self.sql(
            """SELECT COALESCE(-SUM(l.balance), 0) FROM account_move_line l
                WHERE l.parent_state = 'posted' AND l.company_id = %s
                  AND l.tax_line_id IS NOT NULL AND l.date BETWEEN %s AND %s
                  AND NOT EXISTS (
                      SELECT 1 FROM account_account_tag_account_move_line_rel r
                       WHERE r.account_move_line_id = l.id
                         AND r.account_account_tag_id = %s)""",
            company.id,
            *period,
            oss.id if oss else 0,
        )
        return float(amount)

    def left(self, company, taxes):
        """What is on the accounts of these taxes"""
        accounts = taxes.repartition_line_ids.account_id
        [(amount,)] = self.sql(
            """SELECT COALESCE(SUM(balance), 0) FROM account_move_line
                WHERE parent_state = 'posted' AND company_id = %s AND account_id IN %s""",
            company.id,
            tuple(accounts.ids),
        )
        return round(float(amount), 2)

    def home(self, company):
        return self.env["account.tax"].union(*(self.tax(company, i) for i in range(3)))

    def debt(self, moves):
        """What the entries owe to the tax office: the tax group accounts, by SQL"""
        [(amount,)] = self.sql(
            """SELECT -SUM(l.balance) FROM account_move_line l
                WHERE l.move_id IN %s AND l.account_id IN (
                      SELECT tax_payable_account_id FROM account_tax_group
                       UNION SELECT tax_receivable_account_id FROM account_tax_group)""",
            tuple(moves.ids),
        )
        return float(amount)

    def dutch_return(self, period=Q1):
        statement = (
            self.env["l10n.nl.vat.statement"]
            .with_company(self.nl)
            .create(
                {
                    "company_id": self.nl.id,
                    "from_date": period[0],
                    "to_date": period[1],
                }
            )
        )
        statement.statement_update()
        return statement

    def belgian_return(self, period="1q"):
        return self.env["pan.l10n.be.vat.return"].create(
            {"company_id": self.be.id, "year": 2026, "period": period}
        )

    def new(self, company, period=Q1, **values):
        return self.Closing.with_company(company).create(
            {
                "company_id": company.id,
                "date_from": period[0],
                "date_to": period[1],
                **values,
            }
        )

    def without_returns(self):
        """Before the apps of the countries came"""
        return patch.object(
            self.env.registry["res.company"], "_pan_country_returns", lambda self: {}
        )

    def closed_before(self, company, period=Q1):
        with self.without_returns():
            closing = self.new(company, period)
            closing.action_post()
        closing.invalidate_recordset()
        return closing


@tagged("post_install", "-at_install")
@freeze_time("2026-07-10")
class TestCountries(CountriesCommon):
    def test_a_quarter_each(self):
        expected = {self.nl: 144, self.be: 138, self.de: 128}
        for company in self.three:
            self.quarter(company)
            self.assertEqual(self.owed(company), expected[company])
        statement, vat_return = self.dutch_return(), self.belgian_return()
        statement.post()
        self.assertEqual(self.nl.tax_lock_date, Q1[1])
        self.assertFalse(self.be.tax_lock_date or self.de.tax_lock_date)
        vat_return._close()
        self.assertEqual(self.be.tax_lock_date, Q1[1])
        self.assertFalse(self.de.tax_lock_date)
        closing = self.new(self.de)
        closing.action_post()
        self.assertEqual(self.de.tax_lock_date, Q1[1])
        for company, moves in (
            (self.nl, statement.pan_closing_ids.move_ids),
            (self.be, vat_return.closing_move_id),
            (self.de, closing.move_ids),
        ):
            self.assertEqual(moves.company_id, company)
            self.assertEqual(len(moves), 1)
            self.assertEqual(self.debt(moves), expected[company])
            self.assertEqual(self.left(company, self.home(company)), 0)
        # Each takes back its own, and leaves the others alone
        vat_return.action_draft()
        self.assertFalse(self.be.tax_lock_date)
        self.assertEqual(self.left(self.be, self.home(self.be)), -138)
        self.assertEqual(self.left(self.nl, self.home(self.nl)), 0)
        self.assertEqual(self.left(self.de, self.home(self.de)), 0)

    def test_refused_on_the_server(self):
        for company, name in (
            (self.nl, "VAT returns and ICP"),
            (self.be, "VAT Returns"),
        ):
            with (
                self.assertRaisesRegex(ValidationError, f"{company.name}.*{name}"),
                self.cr.savepoint(),
            ):
                self.new(company)
            # Not by the context either
            with self.assertRaises(ValidationError), self.cr.savepoint():
                self.new(company.with_context(pan_tax_closing=True))
            closing = self.new(self.de)
            with self.assertRaises(ValidationError), self.cr.savepoint():
                closing.write({"company_id": company.id})
                closing.write({"country_id": company.country_id.id})
        self.new(self.de, Q2)

    def test_engine_for_a_return(self):
        """What a return calls, whatever the country"""
        for company in self.three:
            self.quarter(company)
            closing = self.Closing._pan_close(company, *Q1)
            self.assertEqual(closing.amount_total, self.owed(company))
            self.assertNotIn("pan_tax_closing", closing.env.context)
        closing = self.Closing._pan_close(self.nl, *Q1)
        with self.assertRaises(ValidationError):
            closing.action_post()

    def test_buttons_and_default(self):
        for companies, can_create, default in (
            ((self.nl,), False, self.nl),
            ((self.be, self.nl), False, self.be),
            ((self.de,), True, self.de),
            ((self.nl, self.de, self.be), True, self.de),
            ((self.be, self.nl, self.de), True, self.de),
        ):
            Closing = self.only(*companies)["pan.tax.closing"]
            for kind in ("list", "kanban", "form"):
                arch = etree.fromstring(Closing.get_view(view_type=kind)["arch"])
                self.assertEqual(arch.get("create") != "0", can_create, kind)
            self.assertEqual(Closing._default_company(), default)
        with Form(self.only(self.nl, self.de)["pan.tax.closing"]) as form:
            self.assertEqual(form.company_id, self.de)
            self.assertTrue(form.can_post)
        old = self.closed_before(self.be)
        self.assertFalse(old.can_post)

    def shows(self, user, *companies):
        env = self.env(
            user=user, context={"allowed_company_ids": [c.id for c in companies]}
        )
        menu = self.env.ref("pan_accounting_tax_closing.menu_pan_tax_closing")
        menus = env["ir.ui.menu"].load_web_menus(False)
        listed = any(menu.id in other["children"] for other in menus.values())
        self.assertEqual(menu.id in menus, listed)
        return listed

    def test_menu(self):
        users = {}
        for name, companies in (
            ("one", self.nl),
            ("two", self.nl | self.be),
            ("three", self.three),
        ):
            users[name] = new_test_user(
                self.env,
                f"countries.{name}",
                "account.group_account_user",
                company_id=companies[0].id,
                company_ids=[Command.set(companies.ids)],
            )
        one, two, three = users.values()
        self.assertFalse(self.shows(one, self.nl))
        self.assertFalse(self.shows(two, self.nl, self.be))
        self.assertFalse(self.shows(two, self.be))
        # The same user, another choice
        self.assertFalse(self.shows(three, self.nl))
        self.assertTrue(self.shows(three, self.de))
        self.assertTrue(self.shows(three, self.nl, self.de))
        self.assertFalse(self.shows(three, self.be, self.nl))
        # What there is stays in reach
        self.closed_before(self.be)
        self.assertTrue(self.shows(two, self.be))
        self.assertFalse(self.shows(two, self.nl))
        # A closing of the Dutch return is on that return
        self.quarter(self.nl)
        self.dutch_return().post()
        self.assertFalse(self.shows(one, self.nl))

    def test_other_chart_and_no_app(self):
        """The country alone does not decide"""
        plain = self.env["res.company"].create(
            {"name": "No Dutch grids", "country_id": self.env.ref("base.nl").id}
        )
        self.env.user.company_ids |= plain
        self.env["account.chart.template"].try_loading(
            "generic_coa", company=plain, install_demo=False
        )
        self.assertFalse(plain._pan_country_return())
        self.new(plain)
        self.quarter(self.nl)
        with self.without_returns():
            closing = self.new(self.nl)
            closing.action_post()
            self.assertEqual(closing.amount_total, self.owed(self.nl))

    def test_branches(self):
        for company, refused in ((self.nl, True), (self.be, True), (self.de, False)):
            company.child_ids = [
                Command.create({"name": f"Shop {company.name}"}),
                Command.create(
                    {"name": f"Own {company.name}", "vat": "NL123456782B90"}
                ),
            ]
            self.env.user.company_ids |= company.child_ids
            self.cr.precommit.run()
            for branch in company.child_ids:
                self.assertEqual(bool(branch._pan_country_return()), refused)
                if refused:
                    with self.assertRaises(ValidationError), self.cr.savepoint():
                        self.new(branch)
                else:
                    self.new(branch)

    # --- From before the country app -------------------------------------------------

    def test_closed_before_belgium(self):
        self.quarter(self.be)
        old = self.closed_before(self.be)
        entry = old.move_ids
        self.assertEqual(old.amount_total, 138)
        self.assertEqual(
            old.with_company(self.be).read(["state"])[0]["state"], "posted"
        )
        with self.assertRaises(ValidationError):
            old.action_post()
        # The VAT of one quarter is moved once
        vat_return = self.belgian_return()
        self.assertIn(old.display_name, vat_return.blocking)
        with self.assertRaisesRegex(UserError, "Reset that to draft"):
            vat_return._close()
        old.action_draft()
        self.assertFalse(entry.exists())
        self.assertEqual(self.be.tax_lock_date, Q1[1])
        with self.assertRaises(ValidationError):
            old.action_post()
        old.unlink()
        vat_return.invalidate_recordset()
        vat_return._close()
        self.assertEqual(self.debt(vat_return.closing_move_id), 138)
        self.assertEqual(self.left(self.be, self.home(self.be)), 0)
        # The date of before is still there
        vat_return.action_draft()
        self.assertEqual(self.be.tax_lock_date, Q1[1])

    def test_next_quarter_after_closing_before(self):
        self.quarter(self.be)
        self.closed_before(self.be)
        self.quarter(self.be, Q2[0])
        vat_return = self.belgian_return("2q")
        self.assertFalse(vat_return.blocking)
        self.assertNotIn("first return", vat_return.warnings or "")
        vat_return._close()
        self.assertEqual(self.debt(vat_return.closing_move_id), 138)
        self.assertEqual(self.be.tax_lock_date, Q2[1])
        vat_return.action_draft()
        self.assertEqual(self.be.tax_lock_date, Q1[1])

    def test_closed_before_the_netherlands(self):
        self.quarter(self.nl)
        old = self.closed_before(self.nl)
        statement = self.dutch_return()
        self.assertIn(old.display_name, statement.pan_check_messages)
        old.action_draft()
        old.unlink()
        statement.post()
        self.assertEqual(self.debt(statement.pan_closing_ids.move_ids), 144)

    # --- Abroad ----------------------------------------------------------------------

    def test_foreign_vat_number(self):
        """The Dutch return is not about the German VAT of a Dutch company"""
        germany = self.env.ref("base.de")
        position = self.env["account.fiscal.position"].create(
            {
                "name": "Germany",
                "company_id": self.nl.id,
                "country_id": germany.id,
                "foreign_vat": VAT["DE"],
            }
        )
        position.with_company(self.nl).action_create_foreign_taxes()
        tax = self.env["account.tax"].search(
            [
                ("company_id", "=", self.nl.id),
                ("country_id", "=", germany.id),
                ("type_tax_use", "=", "sale"),
                ("amount", "=", 19),
            ],
            limit=1,
        )
        self.assertTrue(self.shows(self.env.user, self.nl))
        self.quarter(self.nl)
        move = self.env["account.move"].with_company(self.nl)
        move = move.create(
            {
                "move_type": "out_invoice",
                "partner_id": self.partner_a.id,
                "fiscal_position_id": position.id,
                "invoice_date": DAY,
                "invoice_line_ids": [
                    Command.create(
                        {
                            "name": "Line",
                            "price_unit": 100,
                            "tax_ids": [Command.set(tax.ids)],
                        }
                    )
                ],
            }
        )
        move.action_post()
        closing = self.new(self.nl)
        self.assertEqual(closing.country_id, germany)
        closing.action_post()
        self.assertEqual(closing.amount_total, 19)
        # One lock date, for the Dutch return
        self.assertFalse(self.nl.tax_lock_date)
        statement = self.dutch_return()
        statement.post()
        self.assertEqual(self.debt(statement.pan_closing_ids.move_ids), 144)

    def test_one_stop_shop(self):
        if not self.env.ref("l10n_eu_oss.tag_oss", raise_if_not_found=False):
            self.skipTest("Needs l10n_eu_oss")
        france = self.env.ref("base.fr")
        found = {}
        for company in self.three:
            company.with_company(company)._map_eu_taxes()
            position = self.env["account.fiscal.position"].search(
                [
                    ("company_id", "=", company.id),
                    ("country_id", "=", france.id),
                    ("name", "ilike", "OSS"),
                ],
                limit=1,
            )
            tax = position.map_tax(self.tax(company, 0))
            self.assertEqual(tax.amount, 20)
            self.quarter(company)
            sale = self.book(company, 500, tax, country=france)
            self.assertEqual(sale.amount_tax, 100)
            found[company] = tax
        statement, vat_return = self.dutch_return(), self.belgian_return()
        statement.post()
        self.assertFalse(vat_return.blocking)
        vat_return._close()
        closing = self.new(self.de)
        closing.action_post()
        for company, moves, owed in (
            (self.nl, statement.pan_closing_ids.move_ids, 144),
            (self.be, vat_return.closing_move_id, 138),
            (self.de, closing.move_ids, 128),
        ):
            self.assertEqual(self.debt(moves), owed)
            self.assertEqual(self.owed(company), owed)
            self.assertEqual(
                self.left(company, self.home(company) | found[company]), -100
            )

    def test_settings(self):
        for company, used in ((self.nl, True), (self.be, False), (self.de, True)):
            settings = self.env["res.config.settings"].with_company(company).create({})
            self.assertEqual(settings.pan_uses_tax_closing, used)


@tagged("post_install", "-at_install")
class TestCountriesMenu(HttpCase, CountriesCommon):
    def test_selected_companies(self):
        """The web client sends the selected companies in a cookie"""
        new_test_user(
            self.env,
            "countries.web",
            "account.group_account_user",
            company_id=self.nl.id,
            company_ids=[Command.set(self.three.ids)],
        )
        self.authenticate("countries.web", "countries.web")
        menu = self.env.ref("pan_accounting_tax_closing.menu_pan_tax_closing")
        for companies, shown in (
            (self.nl | self.be, False),
            (self.de, True),
            (self.nl, False),
            (self.nl | self.de, True),
        ):
            self.opener.cookies.set("cids", "-".join(map(str, companies.ids)))
            menus = self.url_open("/web/webclient/load_menus").json()
            self.assertEqual(str(menu.id) in menus, shown, companies.mapped("name"))
