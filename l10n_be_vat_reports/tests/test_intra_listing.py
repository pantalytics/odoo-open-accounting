# Copyright 2026 Pantalytics B.V.
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).

from datetime import date

from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import new_test_user, tagged
from odoo.tools import file_open

from .listing_common import STAND_IN_DIR, ListingCommon

NS = {
    "i": "http://www.minfin.fgov.be/IntraConsignment",
    "c": "http://www.minfin.fgov.be/InputCommon",
}
XSD = "be_vat_intra_consignment.xsd"


@tagged("post_install", "-at_install")
class TestIntraListing(ListingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.goods = cls._tax("VAT-OUT-00-EU-L")
        cls.services = cls._tax("VAT-OUT-00-EU-S")
        cls.triangular = cls._tax("VAT-OUT-00-EU-T")
        cls.dutch = cls._customer("Dutch", "NL123456782B90", "nl")
        cls.french = cls._customer("French", "FR23334175221", "fr")

    def _listing(self, period="01", year=2025, **vals):
        listing = self.env["partner.vat.intra"].create(
            {"period": period, "year": year, **vals}
        )
        listing.get_partners()
        return listing

    def _lines(self, listing):
        return [(c.vat, c.code, c.amount) for c in listing.client_ids]

    def _grids(self, date_from, date_to, company=None):
        """44 + 46 - 48 as the VAT return defines them, straight from the
        journal items: 44 and 46 are credits, 48 is a debit."""
        self.env.flush_all()
        self.env.cr.execute(
            """
            SELECT COALESCE(SUM(CASE WHEN tag.name->>'en_US' LIKE '48%%'
                                     THEN -(line.debit - line.credit)
                                     ELSE line.credit - line.debit END), 0)
              FROM account_move_line line
              JOIN account_move move ON move.id = line.move_id
              JOIN account_account_tag_account_move_line_rel rel
                ON rel.account_move_line_id = line.id
              JOIN account_account_tag tag ON tag.id = rel.account_account_tag_id
             WHERE move.state = 'posted' AND move.company_id = %s
               AND line.date BETWEEN %s AND %s
               AND tag.country_id = %s
               AND tag.name->>'en_US' IN
                   ('44', '46L', '46T', '48s44', '48s46L', '48s46T')
            """,
            (
                (company or self.company).id,
                date_from,
                date_to,
                self.env.ref("base.be").id,
            ),
        )
        return float(self.env.cr.fetchone()[0])

    def test_codes_credit_notes_and_totals(self):
        self._sale(self.dutch, self.goods, 1000.10, "2025-01-05")
        self._sale(self.dutch, self.goods, 200.20, "2025-01-20")
        self._sale(self.dutch, self.goods, 100.05, "2025-01-31", refund=True)
        self._sale(self.dutch, self.services, 50, "2025-01-10")
        self._sale(self.dutch, self.triangular, 75, "2025-01-11")
        # more credited than invoiced this month
        self._sale(self.french, self.services, 30, "2025-01-12")
        self._sale(self.french, self.services, 80, "2025-01-13", refund=True)
        listing = self._listing()
        self.assertEqual(
            self._lines(listing),
            [
                ("FR23334175221", "S", -50.00),
                ("NL123456782B90", "L", 1100.25),  # 1000.10 + 200.20 - 100.05
                ("NL123456782B90", "S", 50.00),
                ("NL123456782B90", "T", 75.00),
            ],
        )
        # 1100.25 + 50 + 75 - 50
        self.assertEqual(listing.amount_total, 1175.25)
        self.assertAlmostEqual(self._grids("2025-01-01", "2025-01-31"), 1175.25)
        self.assertEqual(listing.vat_return_amount, 1175.25)
        self.assertEqual(listing.difference, 0)
        self.assertEqual(
            self.env["partner.vat.intra"]._get_vat_return_amounts(
                self.company, date(2025, 1, 1), date(2025, 1, 31)
            ),
            # 44: 50 + 30, 46: 1000.10 + 200.20 + 75, 48: 100.05 + 80
            {"44": 80.00, "46": 1275.30, "48": 180.05, "total": 1175.25},
        )

    def test_periods(self):
        for day, amount in (
            ("2024-12-31", 1),
            ("2025-01-01", 2),
            ("2025-01-31", 4),
            ("2025-02-01", 8),
            ("2025-03-31", 16),
            ("2025-04-01", 32),
            ("2025-12-31", 64),
            ("2026-01-01", 128),
        ):
            self._sale(self.dutch, self.goods, amount, day)
        for period, first, last, amount in (
            ("01", "2025-01-01", "2025-01-31", 6),  # 2 + 4
            ("02", "2025-02-01", "2025-02-28", 8),
            ("31", "2025-01-01", "2025-03-31", 30),  # 2 + 4 + 8 + 16
            ("32", "2025-04-01", "2025-06-30", 32),
            ("34", "2025-10-01", "2025-12-31", 64),
            ("00", "2025-01-01", "2025-12-31", 126),  # all but 1 and 128
        ):
            with self.subTest(period=period):
                listing = self._listing(period)
                self.assertEqual(str(listing.date_start), first)
                self.assertEqual(str(listing.date_end), last)
                self.assertEqual(listing.amount_total, amount)
                self.assertAlmostEqual(self._grids(first, last), amount)
        self.assertFalse(self._listing("33").client_ids)

    def test_period_code(self):
        model = self.env["partner.vat.intra"]
        listing = model.create({"period_code": "332025"})
        self.assertEqual((listing.period, listing.year), ("33", 2025))
        self.assertEqual((listing.quarter, listing.month), (3, 0))
        self.assertEqual(str(listing.date_start), "2025-07-01")
        for code in ("132025", "352025", "0120", "ab2025", ""):
            with self.subTest(code=code), self.assertRaises(UserError):
                model.create({"period_code": code})

    def test_state_of_the_move(self):
        self._sale(self.dutch, self.goods, 100, "2025-01-05")
        self._sale(self.dutch, self.goods, 20, "2025-01-05", post=False)
        self._sale(self.dutch, self.goods, 3, "2025-01-05", post=False).button_cancel()
        self.assertEqual(self._listing().amount_total, 100)

    def test_other_currency(self):
        dollar = self.setup_other_currency("USD", rates=[("2025-01-01", 3.0)])
        self._sale(self.dutch, self.goods, 100, "2025-01-05", currency_id=dollar.id)
        self._sale(self.french, self.goods, 100, "2025-01-05", currency_id=dollar.id)
        listing = self._listing()
        # 100 USD at 3 USD for a euro is 33.33 EUR, on each invoice
        self.assertEqual([c.amount for c in listing.client_ids], [33.33, 33.33])
        self.assertEqual(listing.amount_total, 66.66)
        self.assertAlmostEqual(self._grids("2025-01-01", "2025-01-31"), 66.66)

    def test_one_line_per_vat_number(self):
        contact = self._customer("Buyer", False, "nl", is_company=False)
        contact.parent_id = self.dutch
        twin = self._customer("Dutch again", raw_vat="nl 1234.56782 b90", country="nl")
        self._sale(self.dutch, self.goods, 100, "2025-01-05")
        self._sale(contact, self.goods, 20, "2025-01-06")
        self._sale(twin, self.goods, 3, "2025-01-07")
        twin.active = False
        listing = self._listing()
        self.assertEqual(self._lines(listing), [("NL123456782B90", "L", 123.00)])
        self.assertEqual(
            listing.client_ids.with_context(active_test=False).partner_ids,
            self.dutch | twin,
        )

    def test_vat_number_prefixes(self):
        greek = self._customer("Greek", raw_vat="GR 123456783", country="gr")
        bare = self._customer("Bare", raw_vat="123.456.783", country="gr")
        northern = self._customer("Belfast", raw_vat="XI123456782", country="uk")
        for partner, amount in ((greek, 10), (bare, 5), (northern, 7)):
            self._sale(partner, self.goods, amount, "2025-01-05")
        listing = self._listing()
        self.assertEqual(
            self._lines(listing),
            [("EL123456783", "L", 15.00), ("XI123456782", "L", 7.00)],
        )
        self.assertFalse(any(listing.client_ids.mapped("issue")))
        self._assert_valid(self._render(listing.create_xml(), listing), XSD)

    def test_customers_to_correct(self):
        """They stay in the listing, so that the total is that of the VAT
        return, and the file waits until they are corrected or removed."""
        expected = {}
        for name, country, vat, tax, issue in (
            ("No number", "de", "", self.goods, "No VAT number"),
            ("Also none", "de", "/", self.goods, "No VAT number"),
            ("Belgian", "be", "BE0477472701", self.goods, "Belgian VAT number"),
            ("Swiss", "ch", "CHE123456788", self.services, "Not a VAT number"),
            ("American", "us", "US123456789", self.goods, "Not a VAT number"),
            ("London", "uk", "GB123456782", self.goods, "Not a VAT number"),
            ("Belfast", "uk", "XI123456782", self.services, "for goods only"),
            ("Typo", "nl", "NL123456783B90", self.goods, "not valid"),
        ):
            partner = self._customer(name, raw_vat=vat, country=country)
            self._sale(partner, tax, 10, "2025-01-05")
            expected[name] = issue
        self._sale(self.dutch, self.goods, 100, "2025-01-05")
        listing = self._listing()
        self.assertEqual(len(listing.client_ids), 9)
        self.assertEqual(listing.partner_wo_vat, 2)
        self.assertEqual(listing.amount_total, 180)
        self.assertEqual(listing.difference, 0)
        for client in listing.client_ids:
            if client.partner_name in expected:
                self.assertIn(expected[client.partner_name], client.issue)
            else:
                self.assertFalse(client.issue)
        with self.assertRaisesRegex(UserError, "Swiss: Not a VAT number"):
            listing.create_xml()

        listing.client_ids.filtered("issue").unlink()
        self.assertEqual(listing.amount_total, 100)
        self.assertEqual(listing.difference, 80)
        listing.create_xml()

    def test_united_kingdom_before_brexit(self):
        british = self._customer("London", raw_vat="GB123456782", country="uk")
        self._sale(british, self.goods, 10, "2020-12-31")
        self.assertFalse(self._listing("12", 2020).client_ids.issue)

    def test_nothing_left_after_credit_note(self):
        self._sale(self.dutch, self.goods, 100, "2025-01-05")
        self._sale(self.dutch, self.goods, 100, "2025-01-06", refund=True)
        listing = self._listing()
        self.assertFalse(listing.client_ids)
        self.assertEqual(listing.difference, 0)
        with self.assertRaises(UserError):
            listing.create_xml()

    def test_domestic_and_export_sales_are_out(self):
        for tax in ("VAT-OUT-21-L", "VAT-OUT-00-CC", "VAT-OUT-00-ROW"):
            self._sale(self.dutch, self._tax(tax), 100, "2025-01-05")
        self.assertFalse(self._listing().client_ids)

    def test_file(self):
        self._sale(self.dutch, self.goods, 1000.10, "2025-02-05")
        self._sale(self.dutch, self.services, 50, "2025-02-05")
        self._sale(self.french, self.goods, 20, "2025-02-05", refund=True)
        for period, tags in (
            ("02", [("Month", "2"), ("Year", "2025")]),
            ("31", [("Quarter", "1"), ("Year", "2025")]),
            ("00", [("Year", "2025")]),
        ):
            with self.subTest(period=period):
                listing = self._listing(period)
                xml = self._render(listing.create_xml(), listing)
                self._assert_valid(xml, XSD)
                node = xml.find("i:IntraListing", NS)
                self.assertEqual(
                    [
                        (el.tag.partition("}")[2], el.text)
                        for el in node.find("i:Period", NS)
                    ],
                    tags,
                )
                self.assertEqual(node.get("ClientsNbr"), "3")
                self.assertEqual(node.get("AmountSum"), "1030.10")
                self.assertEqual(
                    [
                        (
                            client.get("SequenceNumber"),
                            client.find("i:CompanyVATNumber", NS).get("issuedBy"),
                            client.findtext("i:CompanyVATNumber", None, NS),
                            client.findtext("i:Code", None, NS),
                            client.findtext("i:Amount", None, NS),
                        )
                        for client in node.findall("i:IntraClient", NS)
                    ],
                    [
                        ("1", "FR", "23334175221", "L", "-20.00"),
                        ("2", "NL", "123456782B90", "L", "1000.10"),
                        ("3", "NL", "123456782B90", "S", "50.00"),
                    ],
                )
                declarant = node.find("i:Declarant", NS)
                self.assertEqual(
                    [el.text for el in declarant],
                    [
                        "0246697724",
                        self.company.name,
                        "Kerkstraat 1",
                        "2000",
                        "Antwerpen",
                        "BE",
                        "books@example.com",
                        "+32470123456",
                    ],
                )
                self.assertIsNone(node.find("i:Comment", NS))

        # numbers run on after a line is removed, the totals follow
        listing.client_ids[0].unlink()
        listing.comments = "Without the French customer"
        xml = self._render(listing.create_xml(), listing)
        self._assert_valid(xml, XSD)
        node = xml.find("i:IntraListing", NS)
        self.assertEqual(node.get("ClientsNbr"), "2")
        self.assertEqual(node.get("AmountSum"), "1050.10")
        self.assertEqual(
            [c.get("SequenceNumber") for c in node.findall("i:IntraClient", NS)],
            ["1", "2"],
        )
        self.assertEqual(node.findtext("i:Comment", None, NS), listing.comments)

    def test_schema_refuses(self):
        """The check does see what is wrong."""
        self._sale(self.dutch, self.goods, 10, "2025-01-05")
        listing = self._listing()
        action = listing.create_xml()
        schema = listing._get_xml_schema(XSD, STAND_IN_DIR)
        for vals in ({"country": "BE"}, {"country": "GR"}, {"code": "X"}):
            with self.subTest(vals=vals):
                old = listing.client_ids.read(vals)[0]
                listing.client_ids.write(vals)
                self.assertFalse(schema.validate(self._render(action, listing)))
                listing.client_ids.write({key: old[key] for key in vals})
        listing.client_ids.unlink()
        self.assertFalse(schema.validate(self._render(action, listing)))

    def test_declarant(self):
        self._sale(self.dutch, self.goods, 10, "2025-01-05")
        listing = self._listing()
        reference = listing.declarant_reference
        self.assertRegex(reference, r"^0246697724\d{4}$")
        listing.invalidate_recordset()
        self.assertEqual(listing.declarant_reference, reference)

        # a contact for invoices gives its address, not its name
        self.env["res.partner"].create(
            {
                "name": "Jan",
                "type": "invoice",
                "parent_id": self.company.partner_id.id,
                "street": "Dorp 2",
                "zip": "9000",
                "city": "Gent",
                "country_id": self.env.ref("base.be").id,
                "email": "jan@example.com",
                "phone": "09 123 45 67",
            }
        )
        listing = self._listing()
        xml = self._render(listing.create_xml(), listing)
        self.assertEqual(xml.findtext(".//c:Name", None, NS), self.company.name)
        self.assertEqual(xml.findtext(".//c:Street", None, NS), "Dorp 2")

        listing.declarant_partner_id.phone = False
        with self.assertRaisesRegex(UserError, "Phone"):
            listing.create_xml()
        self.company.partner_id.vat = False
        listing = self._listing()
        with self.assertRaisesRegex(UserError, "no Belgian VAT number"):
            listing.create_xml()

    def _create_dutch_company(self):
        netherlands = self.env.ref("base.nl")
        dutch = self._create_company(name="Dutch company", country_id=netherlands.id)
        # the Dutch chart if it is there: its module is no dependency of this one
        charts = self.env["account.chart.template"]._get_chart_template_mapping()
        chart = "nl" if "nl" in charts else "generic_coa"
        self.env["account.chart.template"].try_loading(chart, dutch, install_demo=False)
        self.assertEqual(dutch.account_fiscal_country_id, netherlands)
        return dutch

    def test_companies(self):
        """A Belgian and a Dutch company next to this one."""
        self.env.user.group_ids += self.env.ref("base.group_multi_company")
        belgian = self.setup_other_company(name="Other Belgian")["company"]
        belgian.partner_id.vat = "BE0800123405"
        dutch = self._create_dutch_company()
        dutch_tax = self.env["account.tax"].search(
            [
                ("company_id", "=", dutch.id),
                ("type_tax_use", "=", "sale"),
            ],
            limit=1,
        )
        self.assertTrue(dutch_tax)
        self._sale(self.dutch, self.goods, 1, "2025-01-05")
        self._sale(
            self.dutch,
            self._tax("VAT-OUT-00-EU-L", belgian),
            20,
            "2025-01-05",
            company=belgian,
        )
        self._sale(self.french, dutch_tax, 300, "2025-01-05", company=dutch)
        self.env.user.company_ids += belgian | dutch
        everything = self.env["partner.vat.intra"].with_context(
            allowed_company_ids=(self.company | belgian | dutch).ids
        )
        for company, amount in ((self.company, 1), (belgian, 20), (dutch, 0)):
            with self.subTest(company=company.name):
                listing = everything.create(
                    {"company_id": company.id, "period_code": "012025"}
                )
                listing.get_partners()
                self.assertEqual(listing.amount_total, amount)
                self.assertEqual(listing.vat_return_amount, amount)
                self.assertAlmostEqual(
                    self._grids("2025-01-01", "2025-01-31", company), amount
                )
        # the listing stays with its company when the user changes company
        listing = everything.create({"company_id": belgian.id, "period_code": "012025"})
        self.assertEqual(listing.with_company(self.company).declarant_vat, "0800123405")

    def test_foreign_company_registered_in_belgium(self):
        dutch = self._create_dutch_company()
        dutch.partner_id.vat = "NL123456782B90"
        self.env.user.company_ids += dutch
        listing = self.env["partner.vat.intra"].create({"company_id": dutch.id})
        self.assertFalse(listing.declarant_vat)
        self.env["account.fiscal.position"].create(
            {
                "name": "Belgium",
                "company_id": dutch.id,
                "auto_apply": True,
                "country_id": self.env.ref("base.be").id,
                "foreign_vat": "BE0800123405",
            }
        )
        listing = self.env["partner.vat.intra"].create({"company_id": dutch.id})
        self.assertEqual(listing.declarant_vat, "0800123405")

    def test_branches(self):
        """One VAT number is one listing; a branch with its own files its own."""
        shared, own = self.env["res.company"].create(
            [
                {"name": "Branch", "parent_id": self.company.id},
                {
                    "name": "Own number",
                    "parent_id": self.company.id,
                    "vat": "BE0800123405",
                    "country_id": self.env.ref("base.be").id,
                },
            ]
        )
        self.cr.precommit.run()  # the chart of accounts of the branches
        self.env.user.company_ids += shared | own
        self._sale(self.dutch, self.goods, 1, "2025-01-05")
        self._sale(self.dutch, self.goods, 20, "2025-01-05", company=shared)
        self._sale(self.dutch, self.goods, 300, "2025-01-05", company=own)
        for company, amount in ((self.company, 21), (shared, 21), (own, 300)):
            with self.subTest(company=company.name):
                listing = (
                    self.env["partner.vat.intra"]
                    .with_context(allowed_company_ids=company.ids)
                    .create({"period_code": "012025"})
                )
                listing.get_partners()
                self.assertEqual(listing.amount_total, amount)

    def test_branch_that_the_user_may_not_see(self):
        self.env["res.company"].create({"name": "Hidden", "parent_id": self.company.id})
        user = new_test_user(
            self.env,
            "listing_hidden",
            "account.group_account_user",
            company_id=self.company.id,
            company_ids=[Command.set(self.company.ids)],
        )
        listing = (
            self.env["partner.vat.intra"]
            .with_user(user)
            .create({"period_code": "012025"})
        )
        with self.assertRaisesRegex(UserError, "Hidden"):
            listing.get_partners()

    def test_access(self):
        self._sale(self.dutch, self.goods, 10, "2025-01-05")
        # a customer of another company only, in the books of this one
        other = self.setup_other_company(name="Other")["company"]
        for login, group in (
            ("listing_user", "account.group_account_user"),
            ("listing_admin", "account.group_account_manager"),
        ):
            with self.subTest(group=group):
                user = new_test_user(
                    self.env,
                    login,
                    group,
                    company_id=self.company.id,
                    company_ids=[Command.set((self.company | other).ids)],
                )
                model = self.env["partner.vat.intra"].with_user(user)
                model = model.with_context(allowed_company_ids=self.company.ids)
                listing = model.create({"period_code": "012025"})
                listing.get_partners()
                self.assertEqual(listing.amount_total, 10)
                self._render(listing.create_xml(), listing)
                listing.client_ids.unlink()
                elsewhere = listing.with_context(allowed_company_ids=other.ids)
                elsewhere.invalidate_recordset()
                with self.assertRaises(AccessError):
                    elsewhere.read(["period_code"])
        for login, group in (
            ("listing_employee", "base.group_user"),
            ("listing_billing", "account.group_account_invoice"),
        ):
            with self.subTest(group=group):
                user = new_test_user(self.env, login, group, company_id=self.company.id)
                model = self.env["partner.vat.intra"].with_user(user)
                with self.assertRaises(AccessError):
                    model.create({"period_code": "012025"})

    def test_open_period(self):
        self._sale(self.dutch, self.goods, 10, "2025-05-05")
        model = self.env["partner.vat.intra"]
        for first, last, code in (
            (date(2025, 5, 1), date(2025, 5, 31), "052025"),
            (date(2025, 4, 1), date(2025, 6, 30), "322025"),
            (date(2025, 1, 1), date(2025, 12, 31), "002025"),
        ):
            action = model.action_open_period(self.company, first, last)
            listing = model.browse(action["res_id"])
            self.assertEqual(listing.period_code, code)
            self.assertEqual(listing.amount_total, 10)
        with self.assertRaises(UserError):
            model.action_open_period(self.company, date(2025, 5, 2), date(2025, 5, 31))

    def test_other_language(self):
        self.env["res.lang"]._activate_lang("nl_BE")
        self._sale(self.dutch, self.goods, 10, "2025-01-05")
        listing = self.env["partner.vat.intra"].with_context(lang="nl_BE")
        listing = listing.create({"period_code": "012025"})
        listing.get_partners()
        self.assertEqual(listing.client_ids.code, "L")
        self.assertEqual(listing.vat_return_amount, 10)
        self._assert_valid(self._render(listing.create_xml(), listing), XSD)

    def test_print(self):
        self._sale(self.dutch, self.goods, 1234.5, "2025-01-05")
        listing = self._listing()
        listing.print_vat_intra()
        report = self.env.ref("l10n_be_vat_reports.action_report_l10nvatintraprint")
        html = report._render_qweb_html(report, listing.ids)[0].decode()
        self.assertIn("NL123456782B90", html)
        self.assertIn("1,234.50", html)
        self.assertIn(self.company.name, html)

    def test_imported_schemas(self):
        """Without the two imported schemas there is no check, and nothing is
        looked up on the internet."""
        model = self.env["vat.declaration.mixin"]
        for name in (XSD, "be_vat_client_listing_consignment.xsd"):
            with file_open(f"l10n_be_vat_reports/reports/{name}", "rb") as schema:
                content = schema.read()
            self.assertIn(b"IntervatInputCommon_v0_9.xsd", content)
            self.assertIn(b"IntervatIsoTypes_v0_9.xsd", content)
            self.assertIsNotNone(model._get_xml_schema(name, STAND_IN_DIR))
