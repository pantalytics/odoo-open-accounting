# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
from odoo.tests import TransactionCase, tagged

from odoo.addons.pan_accounting import uninstall_hook

DUTCH = ("nl_NL", "nl_BE")


@tagged("post_install", "-at_install")
class TestMenuName(TransactionCase):
    """The app is called Accounting in the language of the user, not Invoicing."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.menu = cls.env.ref("account.menu_finance")
        langs = cls.env["res.lang"].with_context(active_test=False)
        cls.env["base.language.install"].create(
            {"lang_ids": langs.search([("code", "in", (*DUTCH, "fr_FR"))]).ids}
        ).lang_install()

    def name(self, lang):
        return self.menu.with_context(lang=lang).name

    def upgrade(self):
        self.env["ir.module.module"].search(
            [("name", "=", "pan_accounting")]
        )._update_translations()

    def test_language_installed_later(self):
        for lang in DUTCH:
            self.assertEqual(self.name(lang), "Boekhouding")
        self.assertEqual(self.name("fr_FR"), "Comptabilité")
        self.assertEqual(self.name("en_US"), "Accounting")

    def test_upgrade(self):
        """A database that has the older version shows Odoo's word."""
        self.menu.update_field_translations("name", dict.fromkeys(DUTCH, "Facturatie"))
        self.upgrade()
        for lang in DUTCH:
            self.assertEqual(self.name(lang), "Boekhouding")

    def test_own_name_stays(self):
        self.menu.with_context(lang="nl_NL").name = "Administratie"
        self.upgrade()
        self.assertEqual(self.name("nl_NL"), "Administratie")

    def test_uninstall(self):
        uninstall_hook(self.env)
        self.assertEqual(self.name("en_US"), "Invoicing")
        self.assertEqual(self.name("nl_NL"), "Facturatie")
