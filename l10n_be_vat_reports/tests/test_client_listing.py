# Copyright 2026 Pantalytics B.V.
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).

from unittest.mock import patch

from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import new_test_user, tagged

from odoo.addons.l10n_be_vat_reports.wizard import vat_declaration_mixin

from .listing_common import STAND_IN_DIR, ListingCommon

NS = {"l": "http://www.minfin.fgov.be/ClientListingConsignment"}
XSD = "be_vat_client_listing_consignment.xsd"


@tagged("post_install", "-at_install")
class TestClientListing(ListingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tax_21 = cls._tax("VAT-OUT-21-L")
        cls.tax_6 = cls._tax("VAT-OUT-06-L")
        cls.customer = cls._customer("Customer", "BE0477472701")

    def _listing(self, year="2025", **vals):
        listing = self.env["partner.vat.list"].create({"year": year, **vals})
        listing.get_partners()
        return listing

    def _lines(self, listing):
        return [(c.vat, c.turnover, c.vat_amount) for c in listing.partner_ids]

    def test_turnover_and_vat(self):
        self._sale(self.customer, self.tax_21, 1000, "2025-01-01")
        self._sale(self.customer, self.tax_6, 500, "2025-12-31")
        self._sale(self.customer, self._tax("VAT-OUT-12-L"), 100, "2025-06-01")
        # reverse charge and 0% are turnover without VAT
        self._sale(self.customer, self._tax("VAT-OUT-00-CC"), 40, "2025-06-01")
        self._sale(self.customer, self._tax("VAT-OUT-00-L"), 3, "2025-06-01")
        self._sale(self.customer, self.tax_21, 200, "2025-07-01", refund=True)
        # not in the year, or not posted
        self._sale(self.customer, self.tax_21, 7000, "2024-12-31")
        self._sale(self.customer, self.tax_21, 7000, "2026-01-01")
        self._sale(self.customer, self.tax_21, 7000, "2025-06-01", post=False)
        cancelled = self._sale(
            self.customer, self.tax_21, 7000, "2025-06-01", post=False
        )
        cancelled.button_cancel()
        listing = self._listing()
        # 1000 + 500 + 100 + 40 + 3 - 200 and 210 + 30 + 12 - 42
        self.assertEqual(self._lines(listing), [("BE0477472701", 1443.00, 210.00)])
        self.assertEqual(listing.total_turnover, 1443)
        self.assertEqual(listing.total_vat, 210)

    def test_exports_are_out(self):
        """Nor the sale nor its credit note, which share grid 49 with the
        credit notes on the turnover."""
        export = self._tax("VAT-OUT-00-ROW")
        self._sale(self.customer, self.tax_21, 1000, "2025-01-01")
        self._sale(self.customer, export, 600, "2025-01-01")
        self._sale(self.customer, export, 600, "2025-01-01", refund=True)
        # intra-Community sales belong in the other listing
        self._sale(self.customer, self._tax("VAT-OUT-00-EU-L"), 5, "2025-01-01")
        self.assertEqual(
            self._lines(self._listing()), [("BE0477472701", 1000.00, 210.00)]
        )

    def test_threshold(self):
        """More than 250 euro in the year, excluding VAT, after credit notes."""
        self._sale(self.customer, self.tax_21, 250, "2025-01-01")
        above = self._customer("Above", "BE0800123405")
        self._sale(above, self.tax_21, 100, "2025-01-01")
        self._sale(above, self.tax_21, 150.01, "2025-02-01")
        credited = self._customer("Credited", "BE1000123448")
        self._sale(credited, self.tax_21, 300, "2025-01-01")
        self._sale(credited, self.tax_21, 100, "2025-02-01", refund=True)
        # a credit note on an invoice of last year
        negative = self._customer("Negative", "BE0400111142")
        self._sale(negative, self.tax_21, 400, "2024-12-01")
        self._sale(negative, self.tax_21, 400, "2025-01-01", refund=True)
        listing = self._listing()
        self.assertEqual(
            self._lines(listing),
            # VAT: 21.00 + 31.50, and 21% of 400
            [("BE0400111142", -400.00, -84.00), ("BE0800123405", 250.01, 52.50)],
        )
        self._assert_valid(self._render(listing.create_xml(), listing), XSD)

    def test_number_without_a_country(self):
        """Belgian when it can be, and never left out in silence"""
        for number in (
            "0800123405",
            "TVA 0477.472.701",
            "123",
            "XY 0403.170.701",
            "VAT BE0403170701",
            "BTW-nr. 0404616494",
            "GEEN BTW",
            "NVT",
        ):
            partner = self._customer(number, raw_vat=number)
            partner.country_id = False
            self._sale(partner, self.tax_21, 1000, "2025-01-01")
        lines = {p.vat: p.issue for p in self._listing().partner_ids}
        self.assertFalse(lines["BE0800123405"])
        self.assertFalse(lines["BE0477472701"])
        self.assertFalse(lines["BE0403170701"])
        self.assertFalse(lines["BE0404616494"])
        self.assertEqual(len(lines), 8)
        for number in "123", "XY0403170701", "NVT", "GEENBTW":
            self.assertTrue(lines[number])
        # A right number of another country stays out
        french = self._customer("French", raw_vat="FR23334175221")
        french.country_id = False
        self._sale(french, self.tax_21, 1000, "2025-01-01")
        self.assertEqual(len(self._listing().partner_ids), 8)

    def test_one_line_per_vat_number(self):
        contact = self._customer("Buyer", country="be", is_company=False)
        contact.parent_id = self.customer
        twin = self._customer("Twin", raw_vat="be 0477.472.701")
        old = self._customer("Old number", raw_vat="BE477472701")
        bare = self._customer("Bare", raw_vat="0477472701")
        for amount, partner in enumerate((self.customer, contact, twin, old, bare), 1):
            self._sale(partner, self.tax_21, amount * 100, "2025-01-01")
        twin.active = False
        listing = self._listing()
        self.assertEqual(self._lines(listing), [("BE0477472701", 1500.00, 315.00)])
        self.assertEqual(listing.partner_ids.name, "Customer")

    def test_who_is_listed(self):
        self._sale(self.customer, self.tax_21, 1000, "2025-01-01")
        private = self._customer("Private", is_company=False)
        sole_trader = self._customer("Trader", "BE0800123405", is_company=False)
        foreign = self._customer("Foreign", "NL123456782B90", "nl")
        no_number = self._customer("No number")
        no_country = self._customer("No country", country=None)
        small = self._customer("Small")
        for partner in (private, sole_trader, foreign, no_number, no_country):
            self._sale(partner, self.tax_21, 1000, "2025-01-01")
        self._sale(small, self.tax_21, 10, "2025-01-01")
        listing = self._listing()
        self.assertEqual(
            self._lines(listing),
            [("BE0477472701", 1000.00, 210.00), ("BE0800123405", 1000.00, 210.00)],
        )
        self.assertEqual(listing.missing_vat_partner_ids, no_number | no_country)
        listing.create_xml()
        # Refresh, after the number is filled in
        no_number.vat = "BE0400111142"
        listing.get_partners()
        self.assertEqual(len(listing.partner_ids), 3)
        self.assertEqual(listing.missing_vat_partner_ids, no_country)

    def test_wrong_number(self):
        """One wrong number does not hide the rest of the listing."""
        self._sale(self.customer, self.tax_21, 1000, "2025-01-01")
        wrong = self._customer("Wrong", raw_vat="BE0123456789")
        self._sale(wrong, self.tax_21, 1000, "2025-01-01")
        listing = self._listing()
        self.assertEqual(len(listing.partner_ids), 2)
        with self.assertRaisesRegex(UserError, "Wrong: The VAT number is not valid"):
            listing.create_xml()
        listing.partner_ids.filtered("issue").unlink()
        listing.create_xml()

    def test_other_currency(self):
        dollar = self.setup_other_currency("USD", rates=[("2025-01-01", 2.0)])
        self._sale(
            self.customer, self.tax_21, 1000, "2025-01-01", currency_id=dollar.id
        )
        # 500 EUR, and 21% of it
        self.assertEqual(
            self._lines(self._listing()), [("BE0477472701", 500.00, 105.00)]
        )

    def test_cash_basis(self):
        """The part that is paid in the year, as in the VAT return, and its VAT
        once."""
        account = self.env["account.account"].create(
            {
                "code": "451999",
                "name": "VAT to be paid later",
                "account_type": "liability_current",
                "reconcile": True,
            }
        )
        self.company.tax_exigibility = True
        cash = self.tax_21.copy(
            {
                "name": "21% cash",
                "tax_exigibility": "on_payment",
                "cash_basis_transition_account_id": account.id,
            }
        )
        invoice = self._sale(self.customer, cash, 1000, "2025-11-01")
        for amount, day in ((605, "2025-12-01"), (605, "2026-01-15")):
            self.env["account.payment.register"].with_context(
                active_model="account.move", active_ids=invoice.ids
            ).create({"amount": amount, "payment_date": day}).action_create_payments()
        for year in ("2025", "2026"):
            with self.subTest(year=year):
                self.assertEqual(
                    self._lines(self._listing(year)), [("BE0477472701", 500.00, 105.00)]
                )

    def test_companies(self):
        other = self.setup_other_company(name="Other")["company"]
        self._sale(self.customer, self.tax_21, 1000, "2025-01-01")
        self._sale(
            self.customer,
            self._tax("VAT-OUT-21-L", other),
            500,
            "2025-01-01",
            company=other,
        )
        self.env.user.company_ids += other
        model = self.env["partner.vat.list"].with_context(
            allowed_company_ids=(self.company | other).ids
        )
        for company, amount in ((self.company, 1000), (other, 500)):
            listing = model.create({"company_id": company.id, "year": "2025"})
            listing.get_partners()
            self.assertEqual(listing.total_turnover, amount)

    def test_file(self):
        self._sale(self.customer, self.tax_21, 1000.10, "2025-01-01")
        second = self._customer("Second", "BE0800123405")
        self._sale(second, self.tax_6, 300, "2025-01-01")
        listing = self._listing()
        xml = self._render(listing.create_xml(), listing)
        self._assert_valid(xml, XSD)
        node = xml.find("l:ClientListing", NS)
        self.assertEqual(node.get("ClientsNbr"), "2")
        self.assertEqual(node.get("TurnOverSum"), "1300.10")
        self.assertEqual(node.get("VATAmountSum"), "228.02")  # 210.02 + 18
        self.assertEqual(node.findtext("l:Period", None, NS), "2025")
        self.assertIsNone(node.find("l:Comment", NS))
        self.assertEqual(
            [
                [client.get("SequenceNumber")] + [el.text for el in client]
                for client in node.findall("l:Client", NS)
            ],
            [
                ["1", "0477472701", "1000.10", "210.02"],
                ["2", "0800123405", "300.00", "18.00"],
            ],
        )
        listing.partner_ids[0].unlink()
        xml = self._render(listing.create_xml(), listing)
        self._assert_valid(xml, XSD)
        client = xml.findall(".//l:Client", NS)
        self.assertEqual([c.get("SequenceNumber") for c in client], ["1"])

    def test_check_with_all_schemas(self):
        """With the imported schemas in place, a file that they refuse is not
        handed out."""
        self._sale(self.customer, self.tax_21, 1000, "2025-01-01")
        listing = self._listing()
        with patch.object(
            type(listing),
            "_get_xml_schema",
            lambda self, name: (
                vat_declaration_mixin.VATDeclarationMixin._get_xml_schema(
                    self, name, STAND_IN_DIR
                )
            ),
        ):
            listing.create_xml()
            listing.company_id.partner_id.email = "no address"
            with self.assertRaisesRegex(UserError, "Intervat would refuse this file"):
                listing.create_xml()

    def test_nothing_found(self):
        with self.assertRaisesRegex(UserError, "No data found"):
            self._listing()
        with self.assertRaisesRegex(UserError, "year is not valid"):
            self._listing("25")

    def test_print(self):
        self._sale(self.customer, self.tax_21, 1234.5, "2025-01-01")
        listing = self._listing()
        listing.print_vatlist()
        report = self.env.ref("l10n_be_vat_reports.action_report_l10nvatpartnerlisting")
        html = report._render_qweb_html(report, listing.ids)[0].decode()
        self.assertIn("BE0477472701", html)
        self.assertIn("1,234.50", html)

    def test_correct_a_customer(self):
        wrong = self._customer("Wrong", raw_vat="BE0123456789")
        self._sale(wrong, self.tax_21, 1000, "2025-01-01")
        bare = self._customer("Bare")
        self._sale(bare, self.tax_21, 1000, "2025-01-01")
        listing = self._listing()
        self.assertEqual(listing.partner_ids.action_open_customer()["res_id"], wrong.id)
        self.assertEqual(listing.action_open_missing()["res_id"], bare.id)
        with self.assertRaisesRegex(UserError, "press Refresh"):
            listing.create_xml()
        wrong.vat = bare.vat = "BE0477472701"
        self.assertIsNone(listing.action_refresh(), "It stays on the page")
        self.assertEqual(self._lines(listing), [("BE0477472701", 2000, 420)])
        report = self.env.ref(
            "l10n_be_vat_reports.l10n_be_vat_listing_consignment_xml_report"
        )
        self.assertIn("BE%s %s", report.print_report_name)
        self.assertEqual(listing.display_name, "Annual Client Listing 2025")

    def test_not_in_euro(self):
        self._sale(self.customer, self.tax_21, 1000, "2025-01-01")
        listing = self._listing()
        self.assertTrue(listing.create_xml())
        # A company with entries keeps its currency, so not through the ORM
        self.env.cr.execute(
            "UPDATE res_company SET currency_id = %s WHERE id = %s",
            (self.env.ref("base.USD").id, self.company.id),
        )
        self.env.invalidate_all()
        with self.assertRaisesRegex(UserError, "not in euro"):
            listing.create_xml()

    def test_other_company(self):
        """Every model of both listings"""
        self._sale(self.customer, self.tax_21, 1000, "2025-01-01")
        listing = self._listing()
        intra = self.env["partner.vat.intra"].create({"period_code": "012025"})
        other = self.setup_other_company(name="Other")["company"]
        stranger = new_test_user(
            self.env,
            "client_stranger",
            "account.group_account_manager",
            company_id=other.id,
            company_ids=[Command.set(other.ids)],
        )
        lines = self.env["vat.intra.client"].create({"intra_id": intra.id})
        for record in listing, listing.partner_ids, intra, lines:
            self.assertTrue(record)
            theirs = record.with_user(stranger)
            theirs.invalidate_recordset()
            with self.subTest(model=record._name):
                self.assertFalse(theirs.search([("id", "in", record.ids)]))
                with self.assertRaises(AccessError):
                    theirs.read(["create_date"])
                with self.assertRaises(AccessError):
                    theirs.unlink()

    def test_access(self):
        self._sale(self.customer, self.tax_21, 1000, "2025-01-01")
        vals = {"company_id": self.company.id}
        vals["company_ids"] = [Command.set(self.company.ids)]
        for login, group in (
            ("client_user", "account.group_account_user"),
            ("client_admin", "account.group_account_manager"),
        ):
            user = new_test_user(self.env, login, group, **vals)
            model = self.env["partner.vat.list"].with_user(user)
            listing = model.create({"year": "2025"})
            listing.get_partners()
            self.assertEqual(listing.total_turnover, 1000)
            self._render(listing.create_xml(), listing)
        user = new_test_user(self.env, "client_employee", "base.group_user", **vals)
        with self.assertRaises(AccessError):
            self.env["partner.vat.list"].with_user(user).create({"year": "2025"})
