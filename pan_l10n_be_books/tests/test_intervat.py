# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""The XML file. Its structure is checked with the public parts of the schema that OCA
published; Intervat's own schema is not here, so the file says that it is not checked."""

import base64
import shutil
import tempfile
from pathlib import Path
from unittest.mock import patch

from lxml import etree

from odoo.exceptions import UserError
from odoo.tests import tagged

from ..models import intervat
from .common import SALE, BelgianBooksCommon

NS = {"v": intervat.VAT, "c": intervat.COMMON}
FIXTURES = Path(__file__).parent / "schema"


@tagged("post_install", "-at_install")
class TestIntervat(BelgianBooksCommon):
    def _closed(self, period="1q", **values):
        vat_return = self._make(period, **values)
        vat_return._close()
        return vat_return, etree.fromstring(base64.b64decode(vat_return.xml_file))

    def _structure(self, vat_return):
        return intervat.schema_errors(base64.b64decode(vat_return.xml_file), FIXTURES)

    def test_amounts(self):
        ledger = self._quarter()
        vat_return, root = self._closed()
        found = {
            node.get("GridNumber"): node.text
            for node in root.iterfind(".//v:Amount", NS)
        }
        self.assertEqual(
            found,
            {str(int(grid)): f"{a:.2f}" for grid, a in ledger.amounts().items()},
        )
        self.assertEqual(self._structure(vat_return), [])

    def test_nil_return(self):
        """Grid 71 or 72 is always there"""
        vat_return, root = self._closed()
        nodes = root.findall(".//v:Amount", NS)
        self.assertEqual(
            [(n.get("GridNumber"), n.text) for n in nodes], [("71", "0.00")]
        )
        self.assertEqual(self._structure(vat_return), [])

    def test_period_and_declarant(self):
        for period, name, value in (("1q", "Quarter", "1"), ("11m", "Month", "11")):
            vat_return, root = self._closed(period, year=2025)
            node = root.find(".//v:Period", NS)
            self.assertEqual(node.findtext(f"v:{name}", namespaces=NS), value)
            self.assertEqual(node.findtext("v:Year", namespaces=NS), "2025")
        self.assertEqual(vat_return.xml_name, "VAT-BE0477472701-2025-11.xml")
        self.assertEqual(root.findtext(".//c:VATNumber", namespaces=NS), "0477472701")
        self.assertEqual(root.findtext(".//c:Phone", namespaces=NS), "003225551212")

    def test_refund(self):
        self._book("in_invoice", [(1000, "VAT-IN-V83-21")])
        self._book("in_invoice", [(100, "VAT-IN-V83-21")], "2026-05-05")
        _return, root = self._closed(ask_restitution=True, client_listing_nihil=True)
        self.assertEqual(root.find(".//v:Ask", NS).get("Restitution"), "YES")
        self.assertEqual(root.findtext(".//v:ClientListingNihil", namespaces=NS), "YES")
        # 21 euros: below 50 there is no refund
        _return, root = self._closed("2q", ask_restitution=True)
        self.assertEqual(root.find(".//v:Ask", NS).get("Restitution"), "NO")

    def test_special_characters(self):
        self.company.name = "Peeters & Zonen <Café>"
        _return, root = self._closed()
        self.assertEqual(
            root.findtext(".//c:Name", namespaces=NS), "Peeters & Zonen <Café>"
        )

    def test_missing_address(self):
        self.company.partner_id.write({"email": False, "zip": False})
        self.assertIn("zip, email", self._make().warnings)

    def test_what_is_in_the_file_stays(self):
        vat_return, _root = self._closed()
        with self.assertRaises(UserError):
            vat_return.client_listing_nihil = True
        vat_return.intervat_reference = "123"

    def test_check_says_what_it_did(self):
        """Not checked while Intervat's schemas are not in data/intervat. Once they are,
        the same button checks the same file."""
        self._book("out_invoice", [(100, SALE[21])])
        vat_return, _root = self._closed()
        here = intervat.schema_errors(base64.b64decode(vat_return.xml_file))
        expected = {None: "not_checked", 0: "valid"}
        self.assertEqual(
            vat_return.xml_check,
            expected.get(here if here is None else len(here), "invalid"),
        )
        self.patch(intervat, "SCHEMAS", FIXTURES)
        vat_return.action_check_xml()
        self.assertEqual(vat_return.xml_check, "valid")
        vat_return.sudo().xml_file = base64.b64encode(
            base64.b64decode(vat_return.xml_file).replace(b"Quarter", b"Semester")
        )
        vat_return.action_check_xml()
        self.assertEqual(vat_return.xml_check, "invalid")
        self.assertIn("Semester", vat_return.xml_errors)

    def test_schema_that_is_no_schema(self):
        """A web page saved with the name of a schema does not stop closing"""
        vat_return = self._make()
        with tempfile.TemporaryDirectory() as directory:
            for text in "", "<html><p>Not found<br></html>":
                (Path(directory) / "NewTVA-in.xsd").write_text(text)
                with patch.object(intervat, "SCHEMAS", Path(directory)):
                    vat_return._close()
                self.assertEqual(vat_return.xml_check, "not_checked")
                self.assertIn("NewTVA-in.xsd", vat_return.xml_errors)
                vat_return.action_draft()

    def test_schema_that_needs_a_missing_one(self):
        """Half of the schemas is no check, and none is fetched"""
        vat_return, _root = self._closed()
        with tempfile.TemporaryDirectory() as directory:
            shutil.copy(FIXTURES / "return_structure.xsd", directory)
            document = base64.b64decode(vat_return.xml_file)
            self.assertIsNone(intervat.schema_errors(document, directory))
