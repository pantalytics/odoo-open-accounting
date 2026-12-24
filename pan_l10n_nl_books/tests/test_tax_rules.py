# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""The taxes of a Dutch company against the official rules. The id in the name of a test
is the rule: NL-VAT (Wet OB 1968, Toelichting btw-aangifte), EU (VAT Directive) and
NL-BOOK (duty to keep books)."""

import base64
from datetime import date
from unittest.mock import patch

from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import tagged
from odoo.tools import file_open, html2plaintext

from .common import DutchBooksCommon

XML = b"<?xml version='1.0' encoding='UTF-8'?>\n<Invoice/>"


class TaxRulesCommon(DutchBooksCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.template = cls.env["account.chart.template"].with_company(cls.company)

        def partner(name, country, vat=False):
            return cls.env["res.partner"].create(
                {
                    "name": name,
                    "country_id": cls.env.ref(f"base.{country}").id,
                    "vat": vat,
                    "is_company": True,
                }
            )

        cls.partner_us = partner("Acme Inc.", "us")
        cls.partner_ch = partner("Käserei Zürich", "ch")
        cls.contractor = partner("Bouwbedrijf De Vries", "nl", "NL123456782B90")

    def _needs(self, module, *groups):
        """The user of the tests is an accountant only"""
        if module not in self.env["ir.module.module"]._installed():
            self.skipTest(f"{module} is not installed")
        for group in groups:
            self.env.user.group_ids |= self.env.ref(group)

    def _ref(self, xmlid, company=None):
        return self.template.with_company(company or self.company).ref(xmlid)

    def _draft(self, move_type, partner, lines, position=None, company=None):
        """Lines of (amount, tax on the product), with the taxes the fiscal position makes
        of them: what a user gets without touching a tax."""
        company = company or self.company
        move = (
            self.env["account.move"]
            .with_company(company)
            .create(
                {
                    "move_type": move_type,
                    "partner_id": partner.id,
                    "invoice_date": date(2026, 2, 10),
                    "date": date(2026, 2, 10),
                    **({"fiscal_position_id": position.id} if position else {}),
                }
            )
        )
        side = "taxes_id" if move.is_sale_document() else "supplier_taxes_id"
        for amount, tax in lines:
            product = self.env["product.product"].create(
                {"name": tax, side: [Command.set(self._ref(tax, company).ids)]}
            )
            move.invoice_line_ids = [
                Command.create({"product_id": product.id, "price_unit": amount})
            ]
        return move

    def _book_lines(self, *args, **kwargs):
        move = self._draft(*args, **kwargs)
        move.action_post()
        return move

    def _rubrieken(self):
        """{code: (turnover, VAT)} of what is not zero, with Compare with Odoo equal"""
        statement = self._statement()
        statement.pan_compare_update()
        self.assertTrue(statement.pan_compare_equal, statement.pan_compare_verdict)
        return {
            line.code: (round(line.omzet, 2), round(line.btw, 2))
            for line in statement.line_ids
            if line.code < "5"
            and (line.omzet or line.btw)
            or line.code == "5b"
            and line.btw
        }


@tagged("post_install", "-at_install")
class TestTaxRules(TaxRulesCommon):
    # Sales -------------------------------------------------------------------

    def test_nl_vat_04_exempt_sale(self):
        self._book_lines(
            "out_invoice", self.customer_nl, [(1000, "pan_btw_vrijgesteld")]
        )
        self.assertEqual(self._rubrieken(), {})

    def test_nl_vat_73_exempt_sale_says_why(self):
        note = html2plaintext(self._ref("pan_btw_vrijgesteld").invoice_legal_notes)
        self.assertIn("rtikel 11", note)

    def test_nl_vat_06_55_other_rate_credited_in_its_own_rubriek(self):
        for tax in ("btw_overig", "btw_overig_d"):
            self._book_lines("out_invoice", self.customer_nl, [(100, tax)])
            self._book_lines("out_refund", self.customer_nl, [(100, tax)])
        self.assertEqual(self._rubrieken(), {})

    def test_nl_vat_20_eu_srv_02_service_outside_the_eu(self):
        """EU-SRV-03: 3a has the goods only"""
        invoice = self._book_lines(
            "out_invoice",
            self.partner_us,
            [
                (500, "btw_21"),
                (1000, "btw_21_d"),
                (100, "btw_overig_d"),
                (10, "btw_0_d"),
            ],
        )
        self.assertEqual(invoice.amount_tax, 0)
        self.assertEqual(self._rubrieken(), {"3a": (500, 0)})

    def test_nl_vat_21_eu_exp_01_goods_at_every_rate_exported(self):
        invoice = self._book_lines(
            "out_invoice",
            self.partner_ch,
            [(1000, "btw_9"), (100, "btw_21"), (10, "btw_overig"), (1, "btw_0")],
        )
        self.assertEqual(invoice.amount_tax, 0)
        self.assertEqual(self._rubrieken(), {"3a": (1111, 0)})

    def test_eu_srv_01_every_service_in_the_eu(self):
        self._book_lines(
            "out_invoice",
            self.customer_be,
            [(1000, "btw_21_d"), (100, "btw_overig_d"), (10, "btw_9_d")],
        )
        self.assertEqual(self._rubrieken(), {"3b": (1110, 0)})

    # Purchases ---------------------------------------------------------------

    def test_nl_vat_16_17_domestic_reverse_charge(self):
        """The rate of the work: subcontracting at 21%, painting an old home at 9%"""
        bill = self._book_lines(
            "in_invoice",
            self.contractor,
            [(1000, "btw_9_buy_d"), (100, "btw_9_buy"), (2000, "btw_21_buy_d")],
            position=self._ref("fiscal_position_template_transferred"),
        )
        self.assertEqual(bill.amount_total, 3100)
        self.assertEqual(self._rubrieken(), {"2a": (3100, 519), "5b": (0, 519)})

    def test_nl_vat_36_eu_srv_12_eu_service_on_dutch_real_estate(self):
        bill = self._draft("in_invoice", self.vendor_de, [])
        for tax, amount in (("21", 1000), ("9", 100)):
            tax = self._ref(f"pan_btw_I_{tax}_onroerend")
            self.assertIn(bill.fiscal_position_id, tax.fiscal_position_ids)
            bill.invoice_line_ids = [
                Command.create(
                    {"name": "Roof", "price_unit": amount, "tax_ids": tax.ids}
                )
            ]
        bill.action_post()
        self.assertEqual(bill.amount_total, 1100)
        self.assertEqual(self._rubrieken(), {"2a": (1100, 219), "5b": (0, 219)})

    def _customs(self, move_type, amount):
        carrier = self.vendor_nl
        tax = self._ref("pan_btw_douane")
        return self._book(move_type, carrier, amount, tax)

    def test_nl_vat_31_eu_imp_01_goods_without_a_permit(self):
        self.assertFalse(self.company.pan_article_23)
        bill = self._book_lines(
            "in_invoice", self.partner_us, [(9000, "btw_21_buy"), (1000, "btw_9_buy")]
        )
        self.assertEqual(bill.amount_total, 10000)
        self.assertEqual(self._rubrieken(), {})
        customs = self._customs("in_invoice", 1980)
        self.assertEqual((customs.amount_untaxed, customs.amount_tax), (0, 1980))
        self.assertEqual(self._rubrieken(), {"5b": (0, 1980)})
        self._customs("in_refund", 80)
        self.assertEqual(self._rubrieken(), {"5b": (0, 1900)})

    def test_nl_vat_30_eu_imp_02_goods_with_a_permit(self):
        self.company.pan_article_23 = True
        self.env.invalidate_all()
        self.assertTrue(self.company.pan_article_23)
        self._book_lines(
            "in_invoice", self.partner_us, [(10000, "btw_21_buy"), (100, "btw_9_buy")]
        )
        self.assertEqual(self._rubrieken(), {"4a": (10100, 2109), "5b": (0, 2109)})

    def test_nl_vat_34_eu_srv_13_service_from_outside_the_eu(self):
        """At 4a, whatever the permit for goods is"""
        for permit in (False, True):
            with self.subTest(permit=permit), self.cr.savepoint() as savepoint:
                self.company.pan_article_23 = permit
                self.env.invalidate_all()
                self._book_lines(
                    "in_invoice",
                    self.partner_us,
                    [(1000, "btw_21_buy_d"), (100, "btw_9_buy_d")],
                )
                self.assertEqual(self._rubrieken(), {"4a": (1100, 219), "5b": (0, 219)})
                savepoint.rollback()
                self.env.invalidate_all()

    def test_the_permit_in_the_settings(self):
        """Saving the settings for something else leaves a mapping that somebody made"""
        Settings = self.env["res.config.settings"].with_company(self.company)
        goods, customs = self._ref("btw_21_buy"), self._ref("pan_btw_invoer")
        for permit in (True, False):
            Settings.create({"pan_article_23": permit}).execute()
            self.env.invalidate_all()
            self.assertEqual(self.company.pan_article_23, permit)
            self.assertEqual(goods in customs.original_tax_ids, not permit)
        customs.original_tax_ids = False
        Settings.create({}).execute()
        self.assertFalse(customs.original_tax_ids)

    def test_reload_of_the_chart(self):
        """Reload in the settings keeps the permit and the corrections"""
        self.company.pan_article_23 = True
        self.env.invalidate_all()
        taxes = self.env["account.tax"].with_context(active_test=False)
        mine = taxes.search([("company_id", "=", self.company.id)])
        before = [(t.name, t.original_tax_ids, t.invoice_legal_notes) for t in mine]
        self.env["account.chart.template"].try_loading("nl", self.company)
        self.env.invalidate_all()
        self.assertEqual(taxes.search([("company_id", "=", self.company.id)]), mine)
        after = [(t.name, t.original_tax_ids, t.invoice_legal_notes) for t in mine]
        self.assertEqual(after, before)
        self.assertTrue(self.company.pan_article_23)
        self._book_lines("out_refund", self.customer_nl, [(100, "btw_overig")])
        self.assertEqual(self._rubrieken(), {"1a": (-100, -21)})

    # Invoice -----------------------------------------------------------------

    def test_nl_vat_15_eu_inv_01_reverse_charge_on_the_invoice(self):
        self.env["res.lang"]._activate_lang("nl_NL")
        for tax in ("btw_verk_0", "btw_X0_diensten", "btw_X0_ABC_levering"):
            invoice = self._book("out_invoice", self.customer_de, 100, self._ref(tax))
            for lang in ("en_US", "nl_NL"):
                invoice.partner_id.lang = lang
                html = self.env["ir.actions.report"]._render_qweb_html(
                    "account.report_invoice", invoice.ids
                )[0]
                text = html2plaintext(html.decode())
                self.assertIn("Btw verlegd / VAT reverse-charged", text, (tax, lang))
                self.assertIn("DE123456788", text, (tax, lang))

    # The return --------------------------------------------------------------

    def test_eu_oss_19_foreign_vat_is_no_dutch_rubriek(self):
        tag = self.env.ref("l10n_eu_oss.tag_oss", raise_if_not_found=False)
        if not tag:
            tag = self.env["account.account.tag"].create(
                {"name": "OSS", "applicability": "taxes"}
            )
            self.env["ir.model.data"]._update_xmlids(
                [{"xml_id": "l10n_eu_oss.tag_oss", "record": tag}]
            )
        lines = [
            Command.create(
                {
                    "document_type": document,
                    "repartition_type": kind,
                    "tag_ids": tag.ids,
                }
            )
            for document in ("invoice", "refund")
            for kind in ("base", "tax")
        ]
        tax = self.env["account.tax"].create(
            {"name": "19% DE", "amount": 19, "repartition_line_ids": lines}
        )
        self._book("out_invoice", self.customer_de, 100, tax)
        statement = self._statement()
        self.assertTrue(statement.pan_ready, statement.pan_check_messages)
        self.assertEqual(self._rubrieken(), {})
        # The same tax without the grid is on no return at all
        tax.repartition_line_ids.tag_ids = False
        self._book("out_invoice", self.customer_de, 100, tax)
        self.assertIn("without a Dutch rubriek", self._statement().pan_check_messages)

    # Books -------------------------------------------------------------------

    def test_nl_book_22_audit_trail(self):
        """What the restrictive audit trail of Odoo keeps, and what it does not"""
        self.assertTrue(self.company.restrictive_audit_trail)
        bill = self._book("in_invoice", self.vendor_nl, 100, self.tax["btw_21_buy"])
        names = {
            "a.pdf": b"%PDF-1.4 a bill",
            "a.xml": XML,
            "a.png": base64.b64decode(
                "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwAD"
                "hgGAWjR9awAAAABJRU5ErkJggg=="
            ),
        }
        files = {
            name: self.env["ir.attachment"].create(
                {
                    "name": name,
                    "raw": raw,
                    "res_model": bill._name,
                    "res_id": bill.id,
                }
            )
            for name, raw in names.items()
        }
        with self.assertRaises(UserError):
            files["a.pdf"].unlink()
        bill.button_draft()
        with self.assertRaises(UserError):
            bill.unlink()
        with self.assertRaises(UserError):
            bill.message_ids[:1].unlink()
        # Not kept: an e-invoice (Odoo looks for application/xml and calls it text/xml),
        # a photo of a receipt, and the amount, which can be changed
        (files["a.xml"] | files["a.png"]).unlink()
        bill.invoice_line_ids.price_unit = 90
        bill.action_post()
        self.assertEqual(bill.amount_untaxed, 90)


@tagged("post_install", "-at_install")
class TestTaxesOfBefore(TaxRulesCommon):
    """Companies whose taxes were made before this module corrected them"""

    def _company_of_before(self, country="nl", chart="nl"):
        """As Odoo makes it, without what this module adds"""
        Template = self.env.registry["account.chart.template"]
        company = self.env["res.company"].create(
            {
                "name": f"Before {country} {chart}",
                "country_id": self.env.ref(f"base.{country}").id,
            }
        )
        self.env.user.company_ids |= company
        with (
            patch.object(Template, "_pan_tax_data", lambda *a, **kw: {}),
            patch.object(Template, "_pan_tax_group_data", lambda *a: {}),
        ):
            self.env["account.chart.template"].try_loading(chart, company)
        company.restrictive_audit_trail = False
        return company

    def _has_id(self, tax):
        return tax.get_external_id()[tax.id]

    def _correct(self, companies):
        self.env["account.chart.template"]._pan_correct_taxes(companies)
        self.env.invalidate_all()

    def _state(self, company):
        """Everything of the taxes and fiscal positions"""
        taxes = self.env["account.tax"].with_context(active_test=False)
        return {
            tax.get_external_id()[tax.id]: (
                tax.name,
                tax.active,
                tax.original_tax_ids,
                tax.fiscal_position_ids,
                tax.invoice_legal_notes,
                [
                    (line.tag_ids, line.account_id, line.factor_percent)
                    for line in tax.repartition_line_ids
                ],
            )
            for tax in taxes.search([("company_id", "=", company.id)])
        }

    def test_equal_to_a_new_company(self):
        old, new = self._company_of_before(), self.company
        self._correct(old)

        def maps(company):
            found = {}
            for xmlid, values in self._state(company).items():
                name = xmlid.partition("_")[2]
                if xmlid.startswith(f"account.{company.id}_"):
                    found[name] = (
                        values[0],
                        sorted(values[2].filtered(self._has_id).mapped("name")),
                        sorted(values[3].mapped("name")),
                        values[4],
                        [
                            (tags, account.with_company(company).code, factor)
                            for tags, account, factor in values[5]
                        ],
                    )
            return found

        self.maxDiff = None
        self.assertEqual(maps(old), maps(new))
        self.assertTrue(old.restrictive_audit_trail, "no entries yet")
        self.assertFalse(old.pan_article_23)
        # and again changes nothing
        state = self._state(old)
        self._correct(old)
        self.assertEqual(self._state(old), state)

    def test_what_somebody_changed_stays(self):
        company = self._company_of_before()
        of = {
            key: self._ref(key, company)
            for key in (
                "btw_X1",
                "btw_9",
                "btw_overig",
                "btw_verk_0",
                "btw_X0_diensten",
                "btw_E2",
                "btw_21_buy",
                "btw_ink_0",
            )
        }
        outside = self._ref("fiscal_position_template_non_eu", company)
        # Own tax for goods outside the EU, own notes, own grid, own name
        of["btw_X1"].original_tax_ids -= self._ref("btw_0", company)
        of["btw_verk_0"].invoice_legal_notes = "<p>Mijn tekst</p>"
        of["btw_overig"].refund_repartition_line_ids.tag_ids = False
        own = of["btw_21_buy"].copy(
            {
                "name": "0% Exempt",
                "fiscal_position_ids": outside.ids,
                "original_tax_ids": of["btw_21_buy"].ids,
            }
        )
        of["btw_E2"].original_tax_ids -= of["btw_21_buy"]
        self.env["account.tax"].create(
            {"name": "0% Exempt", "amount": 0, "company_id": company.id}
        )
        self.env["account.tax"].flush_model()
        before = self._state(company)
        self._correct(company)
        after = self._state(company)
        for key in ("btw_X1", "btw_verk_0", "btw_overig", "btw_E2"):
            xmlid = f"account.{company.id}_{key}"
            self.assertEqual(before[xmlid], after[xmlid], key)
        self.assertEqual(outside.map_tax(of["btw_21_buy"]), own)
        note = company.env["mail.activity"].search(
            [("summary", "=", "Check the VAT taxes")], order="id desc", limit=1
        )
        text = html2plaintext(note.note)
        kept = text.partition("somebody changed them:")[2]
        for name in ("0% EX", "0% R", "21% ST O", "21% EX O EU"):
            self.assertIn(name, kept)
        # The rest is corrected
        self.assertIn(
            of["btw_ink_0"], self._ref("btw_21_buy_d", company).replacing_tax_ids
        )

    def test_books_with_entries(self):
        """Entries and returns stay, the audit trail and the import of goods too"""
        old = self._company_of_before()
        old.vat = "NL000099998B57"
        for kind, partner, tax in (
            ("out_invoice", self.customer_nl, "btw_21"),
            ("out_refund", self.customer_nl, "btw_overig"),
            ("out_invoice", self.partner_us, "btw_21_d"),
            ("in_invoice", self.partner_us, "btw_21_buy"),
        ):
            self._book_lines(kind, partner, [(100, tax)], company=old)
        Statement = self.env["l10n.nl.vat.statement"].with_company(old)
        dates = {"from_date": date(2026, 1, 1), "to_date": date(2026, 3, 31)}

        def amounts(statement):
            return {ln.code: (ln.omzet, ln.btw) for ln in statement.line_ids}

        def entries():
            self.env.flush_all()
            self.env.cr.execute(
                "SELECT md5(string_agg(l::text, '' ORDER BY id)) FROM account_move_line l"
                " WHERE company_id = %s",
                [old.id],
            )
            return self.env.cr.fetchall()

        posted = Statement.create(dates)
        posted.statement_update()
        draft = Statement.create({**dates, "name": "Draft"})
        draft.statement_update()
        expected, books = amounts(posted), entries()
        self.assertEqual(expected["1c"], (-100, -21))
        self.assertEqual(expected["3a"][0], 100)
        self._correct(old)
        draft.statement_update()
        self.assertEqual(amounts(draft), expected)
        self.assertEqual(entries(), books)
        posted.post()
        before = amounts(posted)
        self._correct(old)
        self.assertEqual(amounts(posted), before)
        self.assertFalse(old.restrictive_audit_trail)
        self.assertTrue(old.pan_article_23, "goods stay at 4a until somebody says")
        note = self.env["mail.activity"].search(
            [("summary", "=", "Check the VAT taxes")]
        )
        self.assertEqual(len(note), 1)
        text = html2plaintext(note.note)
        self.assertIn("Article 23 Permit", text)
        self.assertIn("Restrictive Audit Trail", text)
        old.pan_article_23 = False
        self.env.invalidate_all()
        bill = self._book_lines(
            "in_invoice", self.partner_us, [(100, "btw_21_buy")], company=old
        )
        self.assertEqual(bill.amount_total, 100)
        self.assertFalse(bill.line_ids.tax_tag_ids)

    def test_an_account_that_was_deleted(self):
        company = self._company_of_before()
        account = self._ref("vat_refund_h_non_eu", company)
        self.env["account.tax.repartition.line"].search(
            [("account_id", "=", account.id)]
        ).account_id = False
        account.unlink()
        self._correct(company)
        note = self.env["mail.activity"].search(
            [("summary", "=", "Check the VAT taxes")], order="id desc", limit=1
        )
        text = html2plaintext(note.note)
        self.assertIn("Customs VAT: 1", text)
        self.assertNotIn("21% R Real Estate:", text)

    def test_nobody_to_tell(self):
        """No accounting administrator has the company: the log says it, by id"""
        company = self._company_of_before()
        self._ref("btw_X1", company).original_tax_ids = False
        nobody = patch.object(
            self.env.registry["res.company"],
            "_pan_accountant",
            lambda company: company.env["res.users"],
        )
        with nobody, self.assertLogs("odoo.addons.pan_l10n_nl_books") as logs:
            self._correct(company)
        self.assertIn(f"Company {company.id} ", logs.output[0])
        self.assertIn(str(self._ref("btw_X1", company).id), logs.output[0])

    def test_other_companies_stay(self):
        belgian = self._company_of_before("be", "generic_coa")
        generic = self._company_of_before("us", "generic_coa")
        branch = self.env["res.company"].create(
            {"name": "Filiaal", "parent_id": self.company.id}
        )
        before = [self._state(c) for c in (belgian, generic, self.company, branch)]
        self._correct(self.env["res.company"].search([]))
        after = [self._state(c) for c in (belgian, generic, self.company, branch)]
        self.assertEqual(before, after)
        self.assertFalse((belgian | generic).filtered("restrictive_audit_trail"))
        self.assertFalse(
            self.env["account.tax"].search([("company_id", "=", branch.id)])
        )
        # A branch has the taxes, and the permit, of its parent
        outside = self._ref("fiscal_position_template_non_eu", branch)
        goods = self._ref("btw_21_buy", branch)
        self.assertEqual(outside.map_tax(goods), self._ref("pan_btw_invoer"))
        branch.pan_article_23 = True
        self.env.invalidate_all()
        self.assertTrue(self.company.pan_article_23)
        self.assertEqual(outside.map_tax(goods), self._ref("btw_E2"))

    def test_every_grid_is_known(self):
        """A row that names a grid, account or tax that is not there would be half a tax"""
        with file_open("pan_l10n_nl_books/data/template/account.tax-nl.csv") as rows:
            self.assertIn("pan_btw_invoer", rows.read())
        taxes = self.env["account.tax"].search([("company_id", "=", self.company.id)])
        ours = taxes.filtered(
            lambda tax: "pan_btw_" in (tax.get_external_id()[tax.id] or "")
        )
        self.assertEqual(len(ours), 7)
        for line in ours.repartition_line_ids.filtered("tag_ids"):
            if line.repartition_type == "tax":
                self.assertTrue(line.account_id, line.tax_id.name)
