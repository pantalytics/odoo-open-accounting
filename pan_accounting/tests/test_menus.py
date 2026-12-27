# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""The names and places of the menus of others, in each language"""

from lxml import etree

from odoo.tests import new_test_user, tagged
from odoo.tools.translate import code_translations

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

NAMES = {
    "account.menu_finance": "Boekhouding",
    "account_credit_control.credit_control_run_menu": "Herinneringsrondes",
    "account_credit_control.credit_control_line_action_menu": "Vervallen posten",
    "account_credit_control.credit_control_communication_action_menu": (
        "Verstuurde herinneringen"
    ),
    "account_credit_control.credit_control_analysis_menu": "Analyse herinneringen",
    "account_credit_control.credit_control_line_action": "Vervallen posten",
    "account_asset_management.account_asset_compute_menu": "Afschrijvingen boeken",
    "account_lock_date_update.account_update_lock_date_menu": "Vergrendelingsdatums",
    "account_reconcile_oca.menu_account_reconcile_model": "Afletteringsmodellen",
    "account_payment_base_oca.account_payment_method_line_menu": "Betaalmethodes",
}
FRENCH = {
    "account_credit_control.credit_control_run_menu": "Séries de rappels",
    "account_credit_control.credit_control_line_action_menu": "Postes échus",
    "account_asset_management.account_asset_compute_menu": (
        "Comptabiliser l'amortissement"
    ),
    "account_lock_date_update.account_update_lock_date_menu": "Dates de verrouillage",
    "account_reconcile_oca.menu_account_reconcile_model": "Modèles de lettrage",
    "account_statement_base.account_bank_statement_line_action": (
        "Lignes d'extrait de compte"
    ),
    "account_credit_control.credit_control_3_time": "3 rappels",
}
OVERDUE = "account_credit_control.credit_control_line_action_menu"
LEDGER = "account_financial_report.menu_general_ledger_wizard"


@tagged("post_install", "-at_install")
class TestMenus(AccountTestInvoicingCommon):
    def install(self, lang):
        self.env["base.language.install"].create(
            {"lang_ids": self.env.ref(f"base.lang_{lang}").ids}
        ).lang_install()

    def name(self, xmlid, lang):
        return self.env.ref(xmlid).with_context(lang=lang).name

    def test_names_in_dutch(self):
        """Also in a language that is installed after us"""
        for lang, code in (("nl", "nl_NL"), ("nl_BE", "nl_BE")):
            self.install(lang)
            for xmlid, name in NAMES.items():
                with self.subTest(lang=lang, menu=xmlid):
                    self.assertEqual(self.name(xmlid, code), name)

    def test_names_in_french(self):
        """Who does the books of a Belgian company in French"""
        for lang, code in (("fr", "fr_FR"), ("fr_BE", "fr_BE")):
            self.install(lang)
            for xmlid, name in FRENCH.items():
                with self.subTest(lang=lang, record=xmlid):
                    self.assertEqual(self.name(xmlid, code), name)

    def test_settings_in_the_language_of_the_user(self):
        for lang, code, headings, policy in (
            ("nl", "nl_NL", ["Indeling ouderdomsanalyse"], "3 herinneringen"),
            ("fr_BE", "fr_BE", ["Configuration de la balance âgée"], "3 rappels"),
        ):
            self.install(lang)
            Settings = self.env["res.config.settings"].with_context(lang=code)
            arch = etree.fromstring(Settings.get_view(view_type="form")["arch"])
            titles = arch.xpath("//app[@name='account']//block/@title")
            self.assertLessEqual(set(headings), set(titles))
            self.assertEqual(
                self.name("account_credit_control.credit_control_3_time", code), policy
            )

    def test_no_advert_for_what_is_here(self):
        """The settings: no advert of Enterprise next to our own, and no empty heading"""
        Settings = self.env["res.config.settings"]
        arch = etree.fromstring(Settings.get_view(view_type="form")["arch"])

        def shown(path):
            [node] = arch.xpath(path)
            chain = [node, *node.iterancestors()]
            return not any(part.get("invisible") in ("1", "True") for part in chain)

        def advert(module):
            return shown(f"//field[@name='module_{module}']")

        for module in (
            "account_batch_payment",
            "account_iso20022",
            "account_reports",
            "account_budget",
            "account_bank_statement_import_qif",
        ):
            self.assertFalse(advert(module), module)
        self.assertFalse(shown("//block[@id='accounting_reports']"))
        self.assertTrue(shown("//block[@id='bank_cash']"))
        # The rates come by themselves when that module of the OCA is there
        rates = "currency_rates_autoupdate" in Settings._fields
        self.assertEqual(advert("currency_rate_live"), not rates)
        # What works in Community stays, and what is not here at all
        for module in "product_margin", "account_extract":
            self.assertTrue(advert(module), module)

    def test_name_of_a_user(self):
        self.install("nl")
        menu = self.env.ref(OVERDUE)
        menu.with_context(lang="nl_NL").name = "Te laat"
        modules = self.env["ir.module.module"].search(
            [("name", "in", ("pan_accounting", "account_credit_control"))]
        )
        modules._update_translations()
        self.env["res.company"]._pan_arrange()
        self.assertEqual(self.name(OVERDUE, "nl_NL"), "Te laat")
        self.assertEqual(self.name(OVERDUE, "en_US"), "Overdue Items")
        menu.with_context(lang="en_US").name = "Late"
        self.env["res.company"]._pan_arrange()
        modules._update_translations()
        self.assertEqual(self.name(OVERDUE, "en_US"), "Late")

    def test_words_of_the_oca(self):
        self.install("nl")
        Line = self.env["credit.control.line"].with_context(lang="nl_NL")
        self.assertEqual(Line.fields_get(["state"])["state"]["string"], "Status")
        Asset = self.env["account.asset"].with_context(lang="nl_NL")
        fields = Asset.fields_get(["value_residual", "salvage_value"])
        self.assertEqual(fields["value_residual"]["string"], "Boekwaarde")
        self.assertEqual(fields["salvage_value"]["string"], "Restwaarde")
        said = code_translations.get_python_translations(
            "account_payment_batch_oca", "nl_NL"
        )
        self.assertEqual(
            said["The invoice '%s' is not in Posted state."],
            "Factuur '%s' is niet geboekt.",
        )

    def test_moved_menu_stays(self):
        menu = self.env.ref(LEDGER)
        self.assertEqual(menu.parent_id, self.env.ref("pan_accounting.menu_ledgers"))
        above = self.env.ref("account.account_closing_menu")
        menu.parent_id = above
        self.env["res.company"]._pan_arrange()
        self.assertEqual(menu.parent_id, above)
        self.env["res.company"]._pan_menus_back()
        self.assertEqual(menu.parent_id, above)

    def test_names_back(self):
        self.install("nl")
        ours = self.name(OVERDUE, "nl_NL")
        self.env["res.company"]._pan_menus_back()
        self.assertEqual(self.name("account.menu_finance", "en_US"), "Invoicing")
        self.assertNotEqual(self.name("account.menu_finance", "nl_NL"), "Boekhouding")
        self.assertEqual(self.name(OVERDUE, "en_US"), "Lines")
        self.assertNotEqual(self.name(OVERDUE, "nl_NL"), ours)

    def test_tax_returns_together(self):
        """Every return hangs under one heading, right after the balance sheet"""
        taxes = self.env.ref("account.account_reports_taxes_and_fiscal_menu")
        self.assertEqual(taxes.sequence, 2)
        for xmlid in (
            "account_financial_report.menu_vat_report_wizard",
            "pan_accounting_year_end.menu_pan_return_due",
            "pan_accounting_tax_closing.menu_pan_tax_closing",
            "pan_accounting_oss.menu_pan_oss_return",
            "pan_accounting_intrastat.menu_pan_intrastat_year",
            "intrastat_product.intrastat_product_intrastat_product_declaration_menu",
            "pan_l10n_nl_books.menu_dutch_vat_return",
            "pan_l10n_nl_books.menu_dutch_audit_file",
            "pan_l10n_nl_kor.menu_kor_overview",
            "pan_l10n_nl_vat_group.menu_vat_group",
            "pan_l10n_be_books.menu_vat_return",
            "l10n_be_vat_reports.partner_vat_list_menu",
        ):
            if menu := self.env.ref(xmlid, raise_if_not_found=False):
                self.assertEqual(menu.parent_id, taxes, xmlid)

    def test_one_menu_per_screen(self):
        """For no role the same report twice under Reporting"""
        reports = self.env.ref("account.menu_finance_reports")
        for group in ("invoice", "readonly", "user", "manager"):
            user = new_test_user(
                self.env,
                login=f"pan_menus_{group}",
                groups=f"base.group_user,account.group_account_{group}",
            )
            menus = self.env["ir.ui.menu"].with_user(user).load_menus(False)
            todo, actions = [reports.id], []
            while todo:
                menu = menus.get(todo.pop())
                if menu:
                    todo += menu["children"]
                    if menu["action_id"]:
                        actions.append((menu["action_model"], menu["action_id"]))
            self.assertEqual(len(actions), len(set(actions)), group)

    def test_message_on_the_bill(self):
        """OCA's has its link as text"""
        company = self.company_data["company"]
        eur = self.env.ref("base.EUR")
        eur.active = True
        company.currency_id = eur
        accounts = self.env["res.partner.bank"].create(
            [
                {
                    "acc_number": number,
                    "partner_id": partner.id,
                    "allow_out_payment": True,
                }
                for number, partner in (
                    ("NL91ABNA0417164300", company.partner_id),
                    ("NL20INGB0001234567", self.partner_a),
                )
            ]
        )
        self.company_data["default_journal_bank"].bank_account_id = accounts[0]
        bill = self.init_invoice(
            "in_invoice", products=self.product_a, partner=self.partner_a, post=True
        )
        bill.partner_bank_id = accounts[1]
        bill.create_account_payment_line()
        order = bill.line_ids.payment_line_ids.order_id
        body = bill.message_ids[0].body
        self.assertIn(f'data-oe-id="{order.id}"', body)
        self.assertNotIn("&lt;", body)
        self.assertFalse(
            bill.message_ids.filtered(lambda message: "&lt;a" in message.body)
        )
