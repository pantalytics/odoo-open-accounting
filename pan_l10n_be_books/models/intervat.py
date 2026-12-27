# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""The XML file of the return for Intervat.

Built from the schema NewTVA-in_v0_9.xsd as OCA published it in OCA/l10n-belgium in 2021.
Intervat's own site could not be read, so a file is marked as not checked until somebody
puts the schemas in ``data/intervat`` (see the README there)."""

import base64
import re
import tempfile
from pathlib import Path

from lxml import etree

from odoo import fields, models
from odoo.exceptions import UserError

from . import grids, intervat_rules

VAT = "http://www.minfin.fgov.be/VATConsignment"
COMMON = "http://www.minfin.fgov.be/InputCommon"
XSD = "http://www.w3.org/2001/XMLSchema"
# There is no refund of less, whatever the period (royal decree no. 4, article 8/1)
REFUND_FROM = 50.0
SCHEMAS = Path(__file__).parent.parent / "data" / "intervat"


def schema_errors(document, folder=None):
    """[error] of an XML document by the schemas in a folder. None when the schema of
    this kind of document, or one that it needs, is not there."""
    parser = etree.XMLParser(resolve_entities=False, no_network=True)
    root = etree.fromstring(document, parser)
    trees = {
        path.name: etree.parse(str(path), parser)
        for path in sorted(Path(folder or SCHEMAS).glob("*.xsd"))
    }
    namespace = etree.QName(root).namespace
    main = [
        name
        for name, tree in trees.items()
        if tree.getroot().get("targetNamespace") == namespace
        and tree.getroot().find(
            f"{{{XSD}}}element[@name='{etree.QName(root).localname}']"
        )
        is not None
    ]
    if not main:
        return None
    with tempfile.TemporaryDirectory() as directory:
        for name, tree in trees.items():
            for tag in ("import", "include"):
                for node in tree.iter(f"{{{XSD}}}{tag}"):
                    # From this folder only, whatever place the schema names
                    wanted = re.split(r"[/\\]", node.get("schemaLocation") or "")[-1]
                    if wanted not in trees:
                        return None
                    node.set("schemaLocation", wanted)
            tree.write(str(Path(directory) / name))
        schema = etree.XMLSchema(etree.parse(str(Path(directory) / main[-1]), parser))
    if schema.validate(root):
        return []
    return [f"{error.line}: {error.message}" for error in schema.error_log]


class VatReturn(models.Model):
    _inherit = "pan.l10n.be.vat.return"

    client_listing_nihil = fields.Boolean(
        string="Nil Customer Listing",
        help="No customers to report on the annual listing. For the last return of the "
        "year, or the last one of the business.",
    )
    ask_restitution = fields.Boolean(string="Ask for a Refund")
    ask_payment = fields.Boolean(string="Ask for Payment Forms")
    intervat_reference = fields.Char(
        string="Intervat Reference",
        copy=False,
        tracking=True,
        help="From the receipt of Intervat. A correction names it.",
    )
    xml_file = fields.Binary(string="Intervat File", readonly=True, copy=False)
    xml_name = fields.Char(readonly=True, copy=False)
    xml_check = fields.Selection(
        [
            ("not_checked", "Not checked against the schema"),
            ("valid", "Follows the schema"),
            ("invalid", "Does not follow the schema"),
        ],
        string="Schema Check",
        readonly=True,
        copy=False,
    )
    xml_errors = fields.Text(string="Schema Errors", readonly=True, copy=False)

    _IN_THE_FILE = {"client_listing_nihil", "ask_restitution", "ask_payment"}

    def write(self, vals):
        if self._IN_THE_FILE & vals.keys() and any(r.state != "draft" for r in self):
            raise UserError(self.env._("Set the return to draft first."))
        return super().write(vals)

    # The file ----------------------------------------------------------------

    def _declarant_values(self):
        """[(element, value)] in the order of the schema"""
        self.ensure_one()
        partner = self.company_id.sudo().partner_id
        phone = re.sub(r"[^\d+]", "", partner.phone or "").replace("+", "00")
        street = " ".join(filter(None, [partner.street, partner.street2]))
        return [
            ("VATNumber", intervat_rules.belgian_number(self.company_id.vat) or ""),
            ("Name", self.company_id.sudo().name or ""),
            ("Street", street),
            ("PostCode", partner.zip or ""),
            ("City", partner.city or ""),
            ("CountryCode", partner.country_id.code or ""),
            ("EmailAddress", partner.email or ""),
            ("Phone", phone),
        ]

    def _file_amounts(self):
        """{grid: amount} that go in the file: what is not zero, and always 71 or 72"""
        amounts = {
            code: amount
            for code, amount in self._amounts().items()
            if code in grids.GRIDS and grids.cents(amount)
        }
        if self.amount_to_receive:
            amounts["72"] = self.amount_to_receive
        else:
            amounts["71"] = self.amount_to_pay
        return dict(sorted(amounts.items()))

    def _xml(self):
        self.ensure_one()

        def add(parent, name, text=None, namespace=VAT, **attributes):
            node = etree.SubElement(parent, f"{{{namespace}}}{name}", attributes)
            node.text = text
            return node

        def yes_no(value):
            return "YES" if value else "NO"

        root = etree.Element(
            f"{{{VAT}}}VATConsignment",
            {"VATDeclarationsNbr": "1"},
            nsmap={None: VAT, "common": COMMON},
        )
        declarant = self._declarant_values()
        declaration = add(
            root,
            "VATDeclaration",
            SequenceNumber="1",
            # Ours, to know the return by: the VAT number and four digits
            DeclarantReference=f"{declarant[0][1]}{self.id % 10000:04d}",
        )
        original = self.replaces_id.intervat_reference
        if original:
            add(declaration, "ReplacedVATDeclaration", original.strip())
        node = add(declaration, "Declarant")
        for name, value in declarant:
            add(node, name, value, COMMON)
        node = add(declaration, "Period")
        kind = "Month" if self.period[-1] == "m" else "Quarter"
        add(node, kind, self.period[:-1])
        add(node, "Year", str(self.year))
        node = add(declaration, "Data")
        for code, amount in self._file_amounts().items():
            add(node, "Amount", f"{amount:.2f}", GridNumber=str(int(code)))
        add(declaration, "ClientListingNihil", yes_no(self.client_listing_nihil))
        add(
            declaration,
            "Ask",
            Restitution=yes_no(
                self.ask_restitution and self.amount_to_receive >= REFUND_FROM
            ),
            Payment=yes_no(self.ask_payment),
        )
        return etree.tostring(
            root, encoding="UTF-8", xml_declaration=True, pretty_print=True
        )

    def _make_xml(self):
        self.ensure_one()
        number = intervat_rules.belgian_number(self.company_id.vat)
        period = self.name.replace("/", "-").replace(" ", "").strip()
        self.xml_file = base64.b64encode(self._xml())
        self.xml_name = f"VAT-BE{number}-{period}.xml"
        self._check_xml()

    def _remove_xml(self):
        self.write(
            {
                "xml_file": False,
                "xml_name": False,
                "xml_check": False,
                "xml_errors": False,
            }
        )

    def _check_xml(self):
        try:
            errors = schema_errors(base64.b64decode(self.xml_file))
        except (etree.XMLSyntaxError, etree.XMLSchemaParseError) as error:
            # A file in the folder that is no schema: that says nothing about the return
            self.write({"xml_check": "not_checked", "xml_errors": str(error)})
            return
        self.xml_check = (
            "not_checked" if errors is None else "invalid" if errors else "valid"
        )
        self.xml_errors = "\n".join(errors or [])

    def action_check_xml(self):
        """Again, when the schemas came after the return"""
        self.ensure_one()
        self.check_access("write")
        if self.xml_file:
            self.sudo()._check_xml()
        return True
