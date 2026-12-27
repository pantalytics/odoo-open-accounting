# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from datetime import date
from unittest import SkipTest

from freezegun import freeze_time

from odoo import Command
from odoo.exceptions import AccessError
from odoo.tests import Form, new_test_user, tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

VAT, INTRA, CLIENTS = "VAT Return", "Intra-Community Listing", "Client Listing"


class BelgianYearCommon(AccountTestInvoicingCommon):
    @classmethod
    @AccountTestInvoicingCommon.setup_country("be")
    def setUpClass(cls):
        super().setUpClass()
        if "pan.l10n.be.vat.return" not in cls.env:
            raise SkipTest("Without the Belgian VAT return")
        cls.Return = cls.env["pan.l10n.be.vat.return"]
        cls.company = cls.env.company
        cls.company.partner_id.write(
            {
                "vat": "BE0477472701",
                "street": "Koningsstraat 1",
                "zip": "1000",
                "city": "Brussel",
                "email": "books@example.com",
                "phone": "+32 2 555 12 12",
            }
        )
        cls.customer = cls.contact("Klant", "be", "BE0403170701")
        cls.german = cls.contact("Beispiel GmbH", "de", "DE123456788")
        cls.high = cls.tax("VAT-OUT-21-L")
        cls.eu = cls.tax("VAT-OUT-00-EU-L")

    @classmethod
    def contact(cls, name, country, vat):
        return cls.env["res.partner"].create(
            {
                "name": name,
                "country_id": cls.env.ref(f"base.{country}").id,
                "vat": vat,
                "is_company": True,
            }
        )

    @classmethod
    def tax(cls, key):
        template = cls.env["account.chart.template"].with_company(cls.company)
        return template.ref(f"attn_{key}")

    def book(self, day, amount, tax=None, partner=None, company=None):
        move = (
            self.env["account.move"]
            .with_company(company or self.company)
            .create(
                {
                    "move_type": "out_invoice",
                    "partner_id": (partner or self.customer).id,
                    "invoice_date": day,
                    "date": day,
                    "invoice_line_ids": [
                        Command.create(
                            {
                                "name": "Line",
                                "price_unit": amount,
                                "tax_ids": [Command.set((tax or self.high).ids)],
                            }
                        )
                    ],
                }
            )
        )
        move.action_post()
        return move

    def file(self, period, year=2025, filed=True):
        vat_return = self.Return.create(
            {"company_id": self.company.id, "year": year, "period": period}
        )
        vat_return._close()
        if filed:
            vat_return.action_file()
        return vat_return

    def due(self, start=date(2025, 1, 1), end=date(2025, 12, 31), company=None):
        return {
            (row["name"], row["date_to"]): (row["state"], row["date_due"])
            for row in (company or self.company)._pan_returns(start, end)
        }


@tagged("post_install", "post_install_l10n", "-at_install")
@freeze_time("2026-02-10")
class TestBelgianYear(BelgianYearCommon):
    def test_quarters(self):
        self.book("2025-05-10", 1000)
        self.book("2025-08-10", 100, self.eu, self.german)
        self.assertEqual(
            self.due(),
            {
                (VAT, date(2025, 6, 30)): ("open", date(2025, 7, 25)),
                (VAT, date(2025, 9, 30)): ("open", date(2025, 10, 25)),
                (INTRA, date(2025, 9, 30)): ("open", date(2025, 10, 25)),
                # The 25th of January 2026 is a Sunday: it stays the 25th
                (VAT, date(2025, 12, 31)): ("open", date(2026, 1, 25)),
                (CLIENTS, date(2025, 12, 31)): ("open", date(2026, 3, 31)),
            },
        )
        closing = self.env["pan.closing"].create({"kind": "year", "day": "2025-12-31"})
        check = closing.check_ids.filtered(lambda check: check.code == "returns")
        self.assertEqual((check.status, check.item_count), ("todo", 5))
        closed = self.file("2q", filed=False)
        self.assertEqual(self.due()[VAT, date(2025, 6, 30)][0], "open")
        closed.action_file()
        self.assertEqual(self.due()[VAT, date(2025, 6, 30)][0], "done")
        self.file("3q")
        self.file("4q")
        check.invalidate_recordset()
        self.assertEqual(check.item_count, 2)
        # Nothing here says that a listing was filed: the bookkeeper does
        rows = self.env["pan.return.due"]._pan_fill()
        states = {(row.name, row.date_to): row.state for row in rows}
        self.assertEqual(states[INTRA, date(2025, 9, 30)], "late")
        self.assertEqual(states[CLIENTS, date(2025, 12, 31)], "open")
        self.assertEqual(states[VAT, date(2026, 3, 31)], "coming")
        self.assertEqual(states[VAT, date(2025, 9, 30)], "done")
        rows.filtered(lambda row: row.name in (INTRA, CLIENTS)).action_filed()
        check.invalidate_recordset()
        self.assertEqual(check.status, "passed")
        rows = self.env["pan.return.due"]._pan_fill()
        listing = rows.filtered(lambda row: row.name == INTRA)
        self.assertEqual(listing.state, "done")
        listing.action_filed()
        self.assertEqual(listing.state, "late")
        self.assertEqual(self.due()[INTRA, date(2025, 9, 30)][0], "open")

    def test_months(self):
        self.company.pan_be_vat_periodicity = "month"
        self.book("2025-05-10", 10)
        rows = self.due()
        self.assertEqual(len(rows), 8)  # No customer above 250 euros
        self.assertEqual(rows[VAT, date(2025, 5, 31)][1], date(2025, 6, 20))
        # The 20th of July 2025 is a Sunday, the 21st a holiday
        self.assertEqual(rows[VAT, date(2025, 6, 30)][1], date(2025, 7, 22))

    def test_from_month_to_quarter(self):
        self.book("2025-01-10", 10)
        self.file("1m")
        rows = self.due()
        self.assertEqual(
            [key[1] for key in rows],
            [
                date(2025, 1, 31),
                date(2025, 2, 28),
                date(2025, 3, 31),
                date(2025, 6, 30),
                date(2025, 9, 30),
                date(2025, 12, 31),
            ],
        )

    def test_correction_counts(self):
        """The last version of a return is what has to be filed"""
        self.book("2025-11-10", 100)
        with freeze_time("2026-01-10"):
            self.file("4q").action_correct()
        self.assertEqual(self.due()[VAT, date(2025, 12, 31)][0], "open")

    def test_filed_elsewhere(self):
        """Locked before the first return here"""
        self.book("2025-05-10", 10)
        self.company.tax_lock_date = date(2025, 9, 30)
        self.assertFalse(self.due())
        self.book("2025-10-10", 10)
        self.assertEqual(list(self.due()), [(VAT, date(2025, 12, 31))])

    def test_open_each(self):
        self.book("2025-08-10", 1000)
        self.book("2025-08-10", 100, self.eu, self.german)
        rows = self.env["pan.return.due"]._pan_fill()
        found = set()
        for row in rows:
            action = row.action_open()
            defaults = {
                key: value
                for key, value in action["context"].items()
                if key.startswith("default_")
            }
            record = self.env[action["res_model"]].with_context(**defaults).create({})
            self.assertEqual(record.company_id, self.company)
            found.add(action["res_model"])
            if action["res_model"] == "pan.l10n.be.vat.return":
                self.assertEqual(record.date_to, row.date_to)
            elif action["res_model"] == "partner.vat.intra":
                self.assertEqual(record.date_end, row.date_to)
            else:
                self.assertEqual(record.year, "2025")
        self.assertEqual(len(found), 3)

    def test_who_marks(self):
        self.book("2025-08-10", 100, self.eu, self.german)
        reader = new_test_user(
            self.env,
            "belgian.reader",
            "account.group_account_readonly",
            company_id=self.company.id,
            company_ids=[Command.set(self.company.ids)],
        )
        rows = self.env["pan.return.due"].with_user(reader)._pan_fill()
        with self.assertRaises(AccessError):
            rows.with_user(reader).action_filed()
        self.assertFalse(self.env["pan.return.filed"].search([]))

    def test_branch_files_with_its_company(self):
        self.company.child_ids = [
            Command.create({"name": "Shop", "vat": "/"}),
            Command.create({"name": "Own number", "vat": "BE0403170701"}),
        ]
        shop, own = self.company.child_ids.sorted("id")
        self.env.user.company_ids |= shop | own
        self.cr.precommit.run()
        self.book("2025-11-10", 10, company=shop)
        self.assertEqual(list(self.due()), [(VAT, date(2025, 12, 31))])
        self.assertFalse(self.due(company=shop))
        self.assertFalse(self.due(company=own))
        self.book("2025-11-10", 10, company=own)
        self.assertEqual(list(self.due(company=own)), [(VAT, date(2025, 12, 31))])

    def test_closed_with_a_tax_closing_before(self):
        if "pan.tax.closing" not in self.env:
            self.skipTest("Needs pan_accounting_tax_closing")
        self.book("2025-08-10", 10)
        closing = self.env["pan.tax.closing"]._pan_close(
            self.company, date(2025, 7, 1), date(2025, 9, 30)
        )
        self.assertEqual(
            {key[1]: value[0] for key, value in self.due().items()},
            {date(2025, 9, 30): "done", date(2025, 12, 31): "open"},
        )
        rows = self.env["pan.return.due"]._pan_fill()
        row = rows.filtered(lambda row: row.date_to == date(2025, 9, 30))
        self.assertEqual((row.res_model, row.res_id), (closing._name, closing.id))

    def test_no_comparison_with_the_returns(self):
        """The Belgian return checks itself. The turnover and its VAT are there."""
        self.book("2025-08-10", 1000)
        self.book("2025-08-10", 100, self.eu, self.german)
        report = self.env["pan.year.report"].create(
            {"report": "vat", "date_to": "2025-12-31"}
        )
        [sheet] = report._pan_sheets()
        self.assertEqual(sheet["title"], "Turnover and VAT")
        accounts, taxes = sheet["blocks"]
        self.env.cr.execute(
            """SELECT -SUM(l.balance) FROM account_move_line l
                 JOIN account_account a ON a.id = l.account_id
                WHERE l.company_id = %s AND l.parent_state = 'posted'
                  AND a.account_type LIKE 'income%%'""",
            [self.company.id],
        )
        self.assertEqual(float(self.env.cr.fetchone()[0]), 1100)
        self.assertEqual(accounts["rows"][-1][1][-1], 1100)
        self.assertEqual(taxes["rows"][-1][1][1:], [1100, 0, 210])


@tagged("post_install", "post_install_l10n", "-at_install")
@freeze_time("2026-04-10")
class TestThreeCountries(BelgianYearCommon):
    """A Dutch, a Belgian and a German company, all with a first quarter"""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        installed = set(cls.env["ir.module.module"]._installed())
        if missing := {"pan_l10n_nl_tax_closing", "l10n_de"} - installed:
            raise SkipTest(f"Needs {', '.join(sorted(missing))}")
        cls.nl = cls.make("nl", "NL000099998B57", "nl")
        cls.de = cls.make("de", "DE123456788", "de_skr03")
        template = cls.env["account.chart.template"]
        cls.taxes = {
            cls.company: cls.high,
            cls.nl: template.with_company(cls.nl).ref("btw_21"),
            cls.de: template.with_company(cls.de).ref("tax_ust_19_skr03"),
        }
        cls.three = cls.company | cls.nl | cls.de
        cls.env.user.company_ids |= cls.three

    @classmethod
    def make(cls, code, vat, chart):
        company = cls.env["res.company"].create(
            {
                "name": f"Company {code.upper()}",
                "country_id": cls.env.ref(f"base.{code}").id,
                "currency_id": cls.env.ref("base.EUR").id,
                "vat": vat,
            }
        )
        cls.env.user.company_ids |= company
        cls.env["account.chart.template"].try_loading(
            chart, company=company, install_demo=False
        )
        return company

    def quarter(self):
        for company, amount in ((self.company, 1000), (self.nl, 2000), (self.de, 4000)):
            self.book("2026-02-10", amount, self.taxes[company], company=company)

    def rows(self, companies, user=None):
        Due = self.env["pan.return.due"].with_context(allowed_company_ids=companies.ids)
        if user:
            Due = Due.with_user(user)
        rows = Due.search(Due.action_list()["domain"])
        return {
            (row.company_id, row.name): (row.state, row.date_due, row.res_model)
            for row in rows
            if row.date_to == date(2026, 3, 31)
        }

    def test_each_its_own(self):
        self.quarter()
        # Nobody asked a German return yet: the first closing says who files one
        belgian = ("open", date(2026, 4, 25), "pan.l10n.be.vat.return")
        dutch = ("open", date(2026, 4, 30), "l10n.nl.vat.statement")
        expected = {(self.company, VAT): belgian, (self.nl, VAT): dutch}
        self.assertEqual(self.rows(self.three), expected)
        row = self.env["pan.return.due"].search(
            [("company_id", "=", self.nl.id), ("date_to", "=", "2026-03-31")]
        )
        with Form.from_action(self.env, row.action_open()) as form:
            self.assertEqual(form.company_id, self.nl)
            self.assertEqual(form.name, "Company NL: 2026-01-01 2026-03-31")
        form.record.unlink()
        closing = self.env["pan.tax.closing"].create(
            {
                "company_id": self.de.id,
                "date_from": date(2026, 1, 1),
                "date_to": date(2026, 3, 31),
            }
        )
        german = ("open", date(2026, 4, 30), "pan.tax.closing")
        expected[self.de, VAT] = german
        self.assertEqual(self.rows(self.three), expected)
        for companies in (self.de, self.nl | self.de):
            user = new_test_user(
                self.env,
                f"three.{len(companies)}",
                "account.group_account_readonly",
                company_id=companies[0].id,
                company_ids=[Command.set(companies.ids)],
            )
            self.assertEqual(
                self.rows(companies, user),
                {key: value for key, value in expected.items() if key[0] in companies},
            )
        closing.action_post()
        # The closing entry of the Dutch return is not a second return
        statement = (
            self.env["l10n.nl.vat.statement"]
            .with_company(self.nl)
            .create(
                {
                    "company_id": self.nl.id,
                    "from_date": date(2026, 1, 1),
                    "to_date": date(2026, 3, 31),
                }
            )
        )
        statement.statement_update()
        statement.post()
        self.assertTrue(statement.pan_closing_ids)
        self.assertEqual(self.rows(self.nl)[self.nl, VAT][0], "open")
        statement.finalize()
        self.file("1q", 2026)
        rows = self.rows(self.three)
        self.assertEqual(len(rows), 3)
        self.assertEqual({row[0] for row in rows.values()}, {"done"})
        self.assertEqual(rows[self.nl, VAT][2], "l10n.nl.vat.statement")

    def test_one_stop_shop(self):
        if "pan.oss.return" not in self.env:
            self.skipTest("Needs pan_accounting_oss")
        self.quarter()
        for company in self.three:
            company.with_company(company)._map_eu_taxes()
            self.env["pan.oss.return"].create(
                {"company_id": company.id, "year": 2026, "quarter": "1"}
            )
        rows = self.rows(self.three)
        for company in self.three:
            self.assertEqual(
                rows[company, "OSS"], ("open", date(2026, 4, 30), "pan.oss.return")
            )

    def test_turnover_with_a_dutch_company(self):
        """The comparison with the Dutch returns leaves the others out"""
        self.quarter()
        report = self.env["pan.year.report"].create(
            {
                "report": "vat",
                "date_to": "2026-12-31",
                "company_ids": [Command.set(self.three.ids)],
            }
        )
        [sheet] = report._pan_sheets()
        self.assertEqual(sheet["title"], "Turnover and VAT Returns")
        accounts, taxes, bridge, boxes = sheet["blocks"][:4]
        self.assertEqual(accounts["rows"][-1][1][-1], 7000)
        self.assertEqual(taxes["rows"][-1][1][1:], [7000, 0, 210 + 420 + 760])
        self.assertEqual([row[1][1] for row in bridge["rows"]], [2000, 2000])
        self.assertEqual(boxes["rows"][0][1][1:], [2000, 0, 2000, 2000, 0, 0])
        report.company_ids = self.de
        [sheet] = report._pan_sheets()
        self.assertEqual(
            (sheet["title"], len(sheet["blocks"])), ("Turnover and VAT", 2)
        )
        self.assertEqual(sheet["blocks"][1]["rows"][-1][1][1:], [4000, 0, 760])
