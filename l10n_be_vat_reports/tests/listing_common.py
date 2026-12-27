# Copyright 2026 Pantalytics B.V.
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl).

from pathlib import Path

from lxml import etree

from odoo.fields import Command

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

STAND_IN_DIR = Path(__file__).parent / "schemas_stand_in"


class ListingCommon(AccountTestInvoicingCommon):
    """A Belgian company with its own customers. The expected figures in the
    tests are added up by hand from the invoices."""

    @classmethod
    @AccountTestInvoicingCommon.setup_country("be")
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        cls.company.partner_id.write(
            {
                "vat": "BE0246697724",
                "street": "Kerkstraat 1",
                "zip": "2000",
                "city": "Antwerpen",
                "email": "books@example.com",
                "phone": "+32 470 12 34 56",
            }
        )

    @classmethod
    def _tax(cls, name, company=None):
        company = company or cls.company
        return cls.env.ref(f"account.{company.id}_attn_{name}")

    @classmethod
    def _customer(cls, name, vat=False, country="be", raw_vat=None, **vals):
        partner = cls.env["res.partner"].create(
            {
                "name": name,
                "vat": vat,
                "country_id": cls.env.ref(f"base.{country}").id if country else False,
                "is_company": True,
                **vals,
            }
        )
        if raw_vat is not None:
            # as imported or written by an older version: not cleaned
            partner.flush_recordset()
            cls.env.cr.execute(
                "UPDATE res_partner SET vat = %s WHERE id = %s", (raw_vat, partner.id)
            )
            partner.invalidate_recordset()
        return partner

    @classmethod
    def _sale(cls, partner, tax, amount, day, refund=False, post=True, **vals):
        company = vals.pop("company", cls.company)
        move = (
            cls.env["account.move"]
            .with_company(company)
            .create(
                {
                    "move_type": "out_refund" if refund else "out_invoice",
                    "partner_id": partner.id,
                    "invoice_date": day,
                    "date": day,
                    "invoice_line_ids": [
                        Command.create(
                            {
                                "name": "Sale",
                                "price_unit": amount,
                                "tax_ids": [Command.set(tax.ids)],
                            }
                        )
                    ],
                    **vals,
                }
            )
        )
        if post:
            move.action_post()
        return move

    def _render(self, action, record):
        report = self.env["ir.actions.report"]._get_report_from_name(
            action["report_name"]
        )
        return etree.fromstring(report._render(report, record.ids, {})[0])

    def _assert_valid(self, xml, schema_name):
        """Against the real schemas if they are in reports/, or else against
        the two of FPS Finance completed with our stand-ins."""
        schema = self.env["vat.declaration.mixin"]._get_xml_schema(
            schema_name, STAND_IN_DIR
        )
        self.assertTrue(schema.validate(xml), str(schema.error_log))
