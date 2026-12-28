# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""Documents on Odoo's real Belgian chart of accounts, and next to it the ledger that
says what the return should be."""

from datetime import date

from odoo import Command

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

from .ledger import Ledger

FEBRUARY = date(2026, 2, 10)
SALE = {21: "attn_VAT-OUT-21-L", 12: "attn_VAT-OUT-12-L", 6: "attn_VAT-OUT-06-L"}


class BelgianBooksCommon(AccountTestInvoicingCommon):
    @classmethod
    @AccountTestInvoicingCommon.setup_country("be")
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls._address(cls.company, "BE0477472701")
        cls.customer = cls._partner("Bakkerij Peeters", "be")
        cls.customer_de = cls._partner("Müller GmbH", "de", "DE123456788")
        cls.vendor = cls._partner("Kantoorhuis Gent", "be", "BE0403170701")
        cls.vendor_de = cls._partner("Lieferant AG", "de", "DE123456788")
        cls.Return = cls.env["pan.l10n.be.vat.return"]

    @classmethod
    def _address(cls, company, vat):
        company.partner_id.write(
            {
                "vat": vat,
                "street": "Koningsstraat 1",
                "zip": "1000",
                "city": "Brussel",
                "country_id": cls.env.ref("base.be").id,
                "email": "books@example.com",
                "phone": "+32 2 555 12 12",
            }
        )

    @classmethod
    def _partner(cls, name, country, vat=False):
        return cls.env["res.partner"].create(
            {
                "name": name,
                "country_id": cls.env.ref(f"base.{country}").id,
                "vat": vat,
                "is_company": True,
            }
        )

    @classmethod
    def _tax(cls, key, company=None):
        company = company or cls.company
        return (
            cls.env["account.chart.template"]
            .with_company(company)
            .ref(key if key.startswith("btw") else f"attn_{key.removeprefix('attn_')}")
        )

    @classmethod
    def _book(
        cls,
        move_type,
        lines,
        day=FEBRUARY,
        partner=None,
        company=None,
        currency=None,
        post=True,
    ):
        """lines: (amount, key of a tax)"""
        company = company or cls.company
        if not partner:
            partner = cls.customer if move_type.startswith("out") else cls.vendor
        move = (
            cls.env["account.move"]
            .with_company(company)
            .create(
                {
                    "move_type": move_type,
                    "partner_id": partner.id,
                    "invoice_date": day,
                    "date": day,
                    "currency_id": (currency or company.currency_id).id,
                    "invoice_line_ids": [
                        Command.create(
                            {
                                "name": "Sample line",
                                "price_unit": amount,
                                "tax_ids": [Command.set(cls._tax(key, company).ids)],
                            }
                        )
                        for amount, key in lines
                    ],
                }
            )
        )
        if post:
            move.action_post()
        return move

    @classmethod
    def _make(cls, period="1q", year=2026, company=None, **values):
        return cls.Return.create(
            {
                "company_id": (company or cls.company).id,
                "year": year,
                "period": period,
                **values,
            }
        )

    @classmethod
    def _amounts(cls, vat_return):
        return {grid: a for grid, a in vat_return._amounts().items() if a}

    def _assert_ledger(self, vat_return, ledger):
        expected, found = ledger.amounts(), self._amounts(vat_return)
        self.assertEqual(
            {grid: f"{amount:.2f}" for grid, amount in found.items()},
            {grid: f"{amount:.2f}" for grid, amount in expected.items()},
        )

    def _quarter(self, day=FEBRUARY):
        """Something of everything"""
        ledger, book = Ledger(), self._book
        book("out_invoice", [(1000.10, SALE[21]), (333.33, SALE[12])], day)
        ledger.sale(1000.10, 21)
        ledger.sale(333.33, 12)
        book("out_invoice", [(200, SALE[6])], day)
        ledger.sale(200, 6)
        book("out_refund", [(100, SALE[21])], day)
        ledger.sale_credit(100, 21)
        book("out_invoice", [(500, "VAT-OUT-00-EU-L")], day, self.customer_de)
        ledger.other_sale("46", 500)
        book("in_invoice", [(400.55, "VAT-IN-V81-21")], day)
        ledger.purchase("81", 400.55, 21)
        book("in_invoice", [(1000, "VAT-IN-V81-21-EU")], day, self.vendor_de)
        ledger.reverse("eu_goods", "81", 1000, 21)
        return ledger
