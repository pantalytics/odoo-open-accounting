# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""Book a quarter of sample invoices on Odoo's real Dutch chart of accounts
and check what lands on the VAT return, the ICP declaration and the XAF
audit file."""

import base64
import io
import zipfile
from datetime import date

from lxml import etree

from odoo import Command
from odoo.tests import tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

from ..models import filing


@tagged("post_install", "-at_install")
class TestDutchBooks(AccountTestInvoicingCommon):
    @classmethod
    @AccountTestInvoicingCommon.setup_country("nl")
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.company.write({"vat": "NL000099998B57", "company_registry": "12345678"})
        nl = cls.env.ref("base.nl")
        tmpl = cls.env["account.chart.template"].with_company(cls.company)
        cls.tax = {
            key: tmpl.ref(key)
            for key in (
                "btw_21",
                "btw_9",
                "btw_X0_producten",
                "btw_X0_diensten",
                "btw_21_buy",
                "btw_I_21",
            )
        }
        Partner = cls.env["res.partner"]
        cls.customer_nl = Partner.create(
            {"name": "Bakkerij Jansen", "country_id": nl.id}
        )
        cls.customer_de = Partner.create(
            {
                "name": "Müller GmbH",
                "country_id": cls.env.ref("base.de").id,
                "vat": "DE123456788",
                "is_company": True,
            }
        )
        cls.customer_be = Partner.create(
            {
                "name": "Dupont SA",
                "country_id": cls.env.ref("base.be").id,
                "vat": "BE0477472701",
                "is_company": True,
            }
        )
        cls.vendor_nl = Partner.create({"name": "Kantoorhuis", "country_id": nl.id})
        cls.vendor_de = Partner.create(
            {
                "name": "Lieferant AG",
                "country_id": cls.env.ref("base.de").id,
                "vat": "DE123456788",
                "is_company": True,
            }
        )
        cls.env["l10n.nl.vat.statement"].search([]).unlink()

    @classmethod
    def _book(cls, move_type, partner, amount, tax, day=date(2026, 2, 10)):
        move = cls.env["account.move"].create(
            {
                "move_type": move_type,
                "partner_id": partner.id,
                "invoice_date": day,
                "date": day,
                "invoice_line_ids": [
                    Command.create(
                        {
                            "name": "Sample line",
                            "quantity": 1,
                            "price_unit": amount,
                            "tax_ids": [Command.set(tax.ids)],
                        }
                    )
                ],
            }
        )
        move.action_post()
        return move

    def _book_quarter(self):
        tax = self.tax
        self._book("out_invoice", self.customer_nl, 1000.10, tax["btw_21"])
        self._book("out_invoice", self.customer_nl, 200.00, tax["btw_9"])
        self._book("out_refund", self.customer_nl, 100.00, tax["btw_21"])
        self._book("out_invoice", self.customer_de, 500.00, tax["btw_X0_producten"])
        self._book("out_invoice", self.customer_de, 250.00, tax["btw_X0_producten"])
        self._book("out_invoice", self.customer_be, 300.00, tax["btw_X0_diensten"])
        self._book("in_invoice", self.vendor_nl, 400.55, tax["btw_21_buy"])
        self._book("in_invoice", self.vendor_de, 1000.00, tax["btw_I_21"])
        # Outside the quarter: must not count.
        self._book(
            "out_invoice", self.customer_nl, 999.00, tax["btw_21"], date(2026, 4, 2)
        )

    def _statement(self):
        statement = self.env["l10n.nl.vat.statement"].create(
            {"from_date": date(2026, 1, 1), "to_date": date(2026, 3, 31)}
        )
        statement.statement_update()
        return statement

    def test_vat_return_totals(self):
        self._book_quarter()
        statement = self._statement()
        lines = {ln.code: ln for ln in statement.line_ids}

        def amounts(code):
            return round(lines[code].omzet, 2), round(lines[code].btw, 2)

        # 1000.10 - 100.00 at 21%: 210.02 - 21.00 VAT
        self.assertEqual(amounts("1a"), (900.10, 189.02))
        self.assertEqual(amounts("1b"), (200.00, 18.00))
        self.assertEqual(round(lines["3b"].omzet, 2), 1050.00)
        # Intra-EU purchase: VAT owed at 4b and deducted at 5b.
        self.assertEqual(amounts("4b"), (1000.00, 210.00))
        self.assertEqual(round(lines["5a"].btw, 2), 417.02)
        # 84.12 on the Dutch bill + 210.00 on the intra-EU purchase
        self.assertEqual(round(lines["5b"].btw, 2), 294.12)
        self.assertEqual(round(lines["5c"].btw, 2), 122.90)

        # Whole euros, in the entrepreneur's favour.
        self.assertEqual(lines["1a"].pan_filing_omzet, 900)
        self.assertEqual(lines["1a"].pan_filing_btw, 189)
        self.assertEqual(lines["5a"].pan_filing_btw, 417)
        self.assertEqual(lines["5b"].pan_filing_btw, 295)
        self.assertEqual(lines["5c"].pan_filing_btw, 122)
        self.assertEqual(statement.pan_filing_total, 122)

    def test_icp_declaration(self):
        self._book_quarter()
        statement = self._statement()
        icp = {ln.partner_id: ln for ln in statement.pan_icp_line_ids}
        self.assertEqual(set(icp), {self.customer_de, self.customer_be})
        self.assertEqual(icp[self.customer_de].amount_goods, 750.00)
        self.assertEqual(icp[self.customer_de].amount_services, 0.0)
        self.assertEqual(icp[self.customer_de].vat, "DE123456788")
        self.assertEqual(icp[self.customer_be].amount_services, 300.00)
        self.assertEqual(statement.pan_icp_total, 1050.00)
        self.assertEqual(statement.pan_icp_deadline, date(2026, 4, 30))
        self.assertTrue(statement.pan_ready, statement.pan_check_messages)

        # Posting keeps the ICP; reset to draft rebuilds it.
        statement.post()
        self.assertEqual(statement.pan_icp_total, 1050.00)
        statement.reset()
        self.assertEqual(statement.pan_icp_total, 1050.00)
        statement.statement_update()
        self.assertEqual(
            round(statement.line_ids.filtered(lambda ln: ln.code == "3b").omzet, 2),
            1050.00,
        )

    def test_checks_before_filing(self):
        no_vat = self.env["res.partner"].create(
            {"name": "Sans Numéro SARL", "country_id": self.env.ref("base.fr").id}
        )
        self._book("out_invoice", no_vat, 80.00, self.tax["btw_X0_producten"])
        untagged_tax = self.env["account.tax"].create(
            {"name": "Home-made 21%", "amount": 21, "type_tax_use": "sale"}
        )
        self._book("out_invoice", self.customer_nl, 100.00, untagged_tax)
        statement = self._statement()
        self.assertFalse(statement.pan_ready)
        self.assertIn(
            "Sans Numéro SARL has no VAT number", statement.pan_check_messages
        )
        self.assertIn(
            "VAT without a Dutch rubriek, so not on this return: INV/",
            statement.pan_check_messages,
        )

    def test_filing_rules(self):
        self.assertEqual(filing.whole_euros(10.99, "payable"), 10)
        self.assertEqual(filing.whole_euros(-10.01, "payable"), -11)
        self.assertEqual(filing.whole_euros(10.01, "deductible"), 11)
        self.assertEqual(filing.whole_euros(10.50, "neutral"), 11)
        self.assertEqual(filing.whole_euros(-10.50, "neutral"), -11)
        self.assertEqual(filing.icp_deadline(date(2026, 1, 31)), date(2026, 2, 28))
        self.assertEqual(filing.icp_deadline(date(2026, 12, 31)), date(2027, 1, 31))
        self.assertEqual(filing.icp_kind("3bg (omzet)"), "goods")
        self.assertEqual(filing.icp_kind("-3bs (omzet)"), "services")
        self.assertEqual(filing.icp_kind("3bt (omzet)"), "abc")
        self.assertIsNone(filing.icp_kind("3a (omzet)"))

    def test_xaf_audit_file(self):
        self._book_quarter()
        export = self.env["xaf.auditfile.export"].create(
            {
                "name": "Q1 2026",
                "company_id": self.company.id,
                "date_start": date(2026, 1, 1),
                "date_end": date(2026, 3, 31),
            }
        )
        export.button_generate()
        self.assertTrue(export.auditfile_success)
        archive = zipfile.ZipFile(io.BytesIO(base64.b64decode(export.auditfile)))
        root = etree.fromstring(archive.read(archive.namelist()[0]))
        ns = {"x": "http://www.auditfiles.nl/XAF/3.2"}
        self.assertEqual(
            root.findtext("x:company/x:taxRegIdent", namespaces=ns), "NL000099998B57"
        )
        transactions = root.find("x:company/x:transactions", namespaces=ns)
        moves = self.env["account.move.line"].search(
            [
                ("company_id", "=", self.company.id),
                ("parent_state", "=", "posted"),
                ("date", ">=", "2026-01-01"),
                ("date", "<=", "2026-03-31"),
            ]
        )
        self.assertEqual(
            int(transactions.findtext("x:linesCount", namespaces=ns)), len(moves)
        )
        self.assertEqual(
            float(transactions.findtext("x:totalDebit", namespaces=ns)),
            float(transactions.findtext("x:totalCredit", namespaces=ns)),
        )
