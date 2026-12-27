# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""Several companies, branches, and a Dutch company in the same database."""

from datetime import date, datetime

from freezegun import freeze_time

from odoo.exceptions import ValidationError
from odoo.tests import new_test_user, tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

from .common import FEBRUARY, SALE, BelgianBooksCommon


@tagged("post_install", "-at_install")
class TestCompanies(BelgianBooksCommon):
    def test_two_belgian_companies(self):
        other = self.setup_other_company(name="Second BV")["company"]
        self._address(other, "BE0403170701")
        self._book("out_invoice", [(100, SALE[21])])
        self._book("out_invoice", [(900, SALE[21])], company=other)
        self.assertEqual(self._amounts(self._make())["03"], 100)
        theirs = self._make(company=other)
        self.assertEqual(self._amounts(theirs)["03"], 900)
        theirs._close()
        self.assertEqual(theirs.closing_move_id.company_id, other)
        self.assertFalse(self.company.tax_lock_date)

    def test_dutch_company(self):
        """Dutch grids have names of their own, and some names are in both countries.
        Nothing of the one is on the return of the other."""
        if not self.env.ref("l10n_nl.tax_report", raise_if_not_found=False):
            # Without the Dutch chart: a Belgian name on a tag of another country
            self._foreign_tag_with_a_belgian_name()
            return
        dutch = self._dutch_company()
        self._book("out_invoice", [(1000, "btw_21")], company=dutch)
        self._book("out_invoice", [(100, SALE[21])])
        vat_return = self._make()
        self.assertEqual(self._amounts(vat_return), {"03": 100, "54": 21, "71": 21})
        with self.assertRaisesRegex(ValidationError, "files no Belgian VAT return"):
            self._make(company=dutch)
        vat_return._close()
        self.assertFalse(dutch.tax_lock_date)
        if "l10n.nl.vat.statement" not in self.env:
            return
        # The Dutch return, with our closing entry in the same database
        statement = (
            self.env["l10n.nl.vat.statement"]
            .with_company(dutch)
            .create(
                {
                    "company_id": dutch.id,
                    "from_date": date(2026, 1, 1),
                    "to_date": date(2026, 3, 31),
                }
            )
        )
        statement.statement_update()
        self.assertEqual(statement.btw_total, 210)

    def _dutch_company(self):
        return AccountTestInvoicingCommon.collect_company_accounting_data.__func__(
            type(self), self._create_dutch()
        )["company"]

    def _create_dutch(self):
        company = self.env["res.company"].create(
            {
                "name": "Dutch B.V.",
                "country_id": self.env.ref("base.nl").id,
                "currency_id": self.env.ref("base.EUR").id,
            }
        )
        self.env.user.company_ids |= company
        self._use_chart_template(company, "nl")
        return company

    def test_menus(self):
        """For who files in Belgium, with the country next to those of another one"""
        abroad = self.env["res.company"].create(
            {"name": "Elsewhere GmbH", "country_id": self.env.ref("base.de").id}
        )
        self.env.user.company_ids |= abroad
        user = new_test_user(
            self.env,
            "belgian_menus",
            "account.group_account_user",
            company_id=self.company.id,
            company_ids=[(6, 0, (self.company | abroad).ids)],
        )
        xmlids = (
            "pan_l10n_be_books.menu_vat_return",
            "l10n_be_vat_reports.l10_be_vat_intra",
            "l10n_be_vat_reports.partner_vat_list_menu",
        )

        def names(companies):
            env = self.env(user=user, context={"allowed_company_ids": companies.ids})
            menus = env["ir.ui.menu"].load_web_menus(False)
            ids = [self.env.ref(xmlid).id for xmlid in xmlids]
            listed = {child for menu in menus.values() for child in menu["children"]}
            self.assertEqual(listed & set(ids), menus.keys() & set(ids))
            return [menus[number]["name"] for number in ids if number in menus]

        own = ["VAT Returns", "Intra-Community Listing", "Annual Client Listing"]
        self.assertEqual(names(self.company), own)
        self.assertFalse(names(abroad))
        self.assertEqual(names(self.company | abroad), [f"{n} (BE)" for n in own])
        # who moved keeps its returns
        self._make()
        self.company.account_fiscal_country_id = self.env.ref("base.de")
        self.assertEqual(len(names(self.company)), 3)

    @freeze_time("2026-12-27")
    def test_a_new_return_is_of_a_period_without_one(self):
        def proposed():
            new = self.Return.new({})
            return new.year, new.period

        self.assertEqual(proposed(), (2026, "3q"))
        self._make(period="3q")
        self.assertEqual(proposed(), (2026, "4q"))
        self._make(period="4q")
        self.assertEqual(proposed(), (2027, "1q"))

    def _foreign_tag_with_a_belgian_name(self):
        tag = self.env["account.account.tag"].create(
            {
                "name": "03",
                "applicability": "taxes",
                "country_id": self.env.ref("base.nl").id,
            }
        )
        invoice = self._book("out_invoice", [(100, SALE[21])])
        invoice.invoice_line_ids.tax_tag_ids |= tag
        self.assertEqual(self._amounts(self._make())["03"], 100)

    def test_branches(self):
        """A branch is on the return of its company, unless it has its own number"""
        self.company.child_ids = [
            (0, 0, {"name": "Shop"}),
            (0, 0, {"name": "Own number", "vat": "BE0403170701"}),
        ]
        shop, own = self.company.child_ids.sorted("id")
        self.env.user.company_ids |= shop | own
        self.cr.precommit.run()
        for company, amount in ((self.company, 100), (shop, 20), (own, 3)):
            self._book("out_invoice", [(amount, SALE[21])], company=company)
        self.assertEqual(self._amounts(self._make())["03"], 120)
        with self.assertRaises(ValidationError):
            self._make(company=shop)
        vat_return = self._make(company=own)
        self.assertEqual(self._amounts(vat_return)["03"], 3)
        vat_return._close()
        self.assertEqual(vat_return.closing_move_id.company_id, own)

    @freeze_time("2026-04-10")
    def test_branch_corrects_while_the_company_is_locked(self):
        self.patch(self.env.cr, "now", lambda: datetime(2026, 4, 10))
        self.company.child_ids = [(0, 0, {"name": "Own number", "vat": "BE0403170701"})]
        own = self.company.child_ids
        self.env.user.company_ids |= own
        self.cr.precommit.run()
        theirs, ours = self._make(company=own), self._make()
        self.assertIn("Own number", ours.warnings)
        theirs._close()
        theirs.action_file()
        ours.invalidate_recordset()
        self.assertNotIn("Own number", ours.warnings)
        ours._close()
        correction = self.Return.browse(theirs.action_correct()["res_id"])
        sale = self._book("out_invoice", [(100, SALE[21])], company=own)
        self.assertEqual(sale.date, FEBRUARY)
        correction.action_update()
        self.assertEqual(self._amounts(correction)["03"], 100)
        correction._close()
        late = self._book("out_invoice", [(100, SALE[21])], company=own)
        self.assertGreater(late.date, date(2026, 3, 31))

    def test_periodicity_of_each_company(self):
        other = self.setup_other_company(name="Monthly BV")["company"]
        self._address(other, "BE0403170701")
        other.pan_be_vat_periodicity = "month"
        other.tax_lock_date = date(2026, 1, 31)
        self.company.tax_lock_date = date(2025, 12, 31)
        for company, period in ((other, "2m"), (self.company, "1q")):
            vat_return = self.Return.with_context(default_company_id=company.id)
            self.assertEqual(vat_return.create({}).period, period)

    def test_periods_do_not_overlap(self):
        self._make("1m")
        self._make("2q")
        with (
            self.assertRaisesRegex(ValidationError, "2026/01"),
            self.cr.savepoint(),
        ):
            self._make("1q")
        with (
            self.assertRaisesRegex(ValidationError, "2026/Q2"),
            self.cr.savepoint(),
        ):
            self._make("5m")
        self.assertEqual(self._make("2m").date_from.month, FEBRUARY.month)
