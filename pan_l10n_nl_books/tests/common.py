# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""Sample invoices on Odoo's real Dutch chart of accounts."""

from datetime import date

from odoo import Command

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


class DutchBooksCommon(AccountTestInvoicingCommon):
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
