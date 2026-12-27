# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from datetime import date

from odoo import Command

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

FEB = date(2026, 2, 10)
MAR = date(2026, 3, 10)


class IntrastatCommon(AccountTestInvoicingCommon):
    """A Dutch trader. Dutch only for the chart of accounts: nothing in the module knows
    about a country."""

    @classmethod
    @AccountTestInvoicingCommon.setup_country("nl")
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        cls.road = cls.env.ref("intrastat_product.intrastat_transport_3")
        cls.company.write(
            {"vat": "NL000099998B57", "intrastat_transport_id": cls.road.id}
        )
        cls.code = cls.env["hs.code"].create({"local_code": "94051140"})
        cls.code_units = cls.env["hs.code"].create(
            {
                "local_code": "85171300",
                "intrastat_unit_id": cls.env.ref(
                    "intrastat_product.intrastat_unit_pce"
                ).id,
            }
        )
        cls.lamp = cls._product("Lamp", cls.code, 2.5, "nl")
        cls.phone = cls._product("Phone", cls.code_units, 0.2, "cn")
        cls.service = cls.env["product.product"].create(
            {"name": "Advice", "type": "service"}
        )
        cls.freight = cls.env["product.product"].create(
            {"name": "Freight", "type": "service", "is_accessory_cost": True}
        )
        cls.german = cls._partner("Müller GmbH", "de", "DE123456788")
        cls.belgian = cls._partner("Dupont SA", "be", "BE0477472701")
        cls.person = cls._partner("Jan Schmidt", "de", False, is_company=False)

    @classmethod
    def _product(cls, name, code, weight, origin):
        return cls.env["product.product"].create(
            {
                "name": name,
                "type": "consu",
                "weight": weight,
                "hs_code_id": code.id,
                "origin_country_id": cls.env.ref(f"base.{origin}").id,
                "taxes_id": False,
                "supplier_taxes_id": False,
            }
        )

    @classmethod
    def _partner(cls, name, country, vat, **vals):
        return cls.env["res.partner"].create(
            {
                "name": name,
                "country_id": cls.env.ref(f"base.{country}").id,
                "vat": vat,
                "is_company": True,
                **vals,
            }
        )

    @classmethod
    def _invoice(cls, move_type, partner, lines, day=FEB, post=True, **vals):
        """lines: (product, quantity, price)"""
        move = cls.env["account.move"].create(
            {
                "move_type": move_type,
                "partner_id": partner.id,
                "invoice_date": day,
                "date": day,
                "invoice_line_ids": [
                    Command.create(
                        {
                            "product_id": product.id,
                            "quantity": quantity,
                            "price_unit": price,
                            "tax_ids": [Command.clear()],
                        }
                    )
                    for product, quantity, price in lines
                ],
                **vals,
            }
        )
        if post:
            move.action_post()
        return move

    @classmethod
    def _declaration(cls, flow="dispatches", day=FEB, gather=True, **vals):
        declaration = cls.env["intrastat.product.declaration"].create(
            {
                "company_id": cls.company.id,
                "year": str(day.year),
                "month": f"{day.month:02}",
                "declaration_type": flow,
                **vals,
            }
        )
        if gather:
            declaration.action_gather()
        return declaration

    @classmethod
    def _done(cls, *args, **vals):
        declaration = cls._declaration(*args, **vals)
        declaration.draft2confirmed()
        declaration.confirmed2done()
        return declaration

    def _rows(self, declaration):
        """(code, country, nature, VAT number, weight, units, value) as declared"""
        return sorted(
            (
                line.hs_code_id.local_code,
                line.src_dest_country_code,
                line.transaction_code,
                line.vat or "",
                round(line.weight, 3),
                line.suppl_unit_qty,
                round(line.amount_company_currency, 2),
            )
            for line in declaration.declaration_line_ids
        )

    def _messages(self, declaration, blocking=None):
        checks = declaration.pan_check_ids
        if blocking is not None:
            checks = checks.filtered(lambda check: check.blocking == blocking)
        return checks.mapped("message")
