# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from odoo import Command

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

Q1, Q2, Q3 = date(2026, 1, 1), date(2026, 4, 1), date(2026, 7, 1)


def cents(amount):
    return float(Decimal(amount).quantize(Decimal("0.01"), ROUND_HALF_UP))


class OssCommon(AccountTestInvoicingCommon):
    """A Dutch shop with the taxes of Odoo's own map. Dutch only for the chart of accounts:
    nothing in the module knows about a country."""

    @classmethod
    @AccountTestInvoicingCommon.setup_country("nl")
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        cls.company.vat = "NL000099998B57"
        cls.company._map_eu_taxes()
        cls.goods = cls.env["product.product"].create({"name": "Lamp", "type": "consu"})
        cls.service = cls.env["product.product"].create(
            {"name": "Download", "type": "service", "pan_digital_service": True}
        )

    @classmethod
    def country(cls, code):
        return cls.env.ref(f"base.{code.lower()}")

    @classmethod
    def buyer(cls, code, **vals):
        return cls.env["res.partner"].create(
            {
                "name": f"Customer {code}",
                "country_id": cls.country(code).id,
                "vat": "/",
                **vals,
            }
        )

    @classmethod
    def oss(cls, code, rate, company=None):
        tax = cls.env["account.tax"].search(
            [
                ("company_id", "=", (company or cls.company).id),
                ("pan_oss_country_id", "=", cls.country(code).id),
                ("amount", "=", rate),
            ],
            limit=1,
        )
        assert tax, f"No OSS tax {code} {rate}"
        return tax

    @classmethod
    def sell(cls, day, code, *lines, refund=False, post=True, partner=None, **vals):
        """lines: (product, amount without VAT, tax)"""
        move = (
            cls.env["account.move"]
            .with_company(vals.pop("company", cls.company))
            .create(
                {
                    "move_type": "out_refund" if refund else "out_invoice",
                    "partner_id": (partner or cls.buyer(code)).id,
                    "invoice_date": day,
                    "date": day,
                    "invoice_line_ids": [
                        Command.create(
                            {
                                "product_id": product.id,
                                "name": product.name,
                                "price_unit": amount,
                                "tax_ids": [Command.set(tax.ids if tax else [])],
                            }
                        )
                        for product, amount, tax in lines
                    ],
                    **vals,
                }
            )
        )
        if post:
            move.action_post()
        return move

    @classmethod
    def credit(cls, move, day, amount=None):
        """A credit note made from the invoice, for all of it or for an amount"""
        wizard = (
            cls.env["account.move.reversal"]
            .with_context(active_model="account.move", active_ids=move.ids)
            .create({"date": day, "journal_id": move.journal_id.id})
        )
        note = cls.env["account.move"].browse(wizard.refund_moves()["res_id"])
        if amount:
            note.invoice_line_ids[0].price_unit = amount
        note.invoice_date = day
        note.action_post()
        return note

    @classmethod
    def ret(cls, day, company=None, update=True):
        ret = cls.env["pan.oss.return"].create(
            {
                "company_id": (company or cls.company).id,
                "year": day.year,
                "quarter": str((day.month + 2) // 3),
            }
        )
        if update:
            ret.action_update()
        return ret

    def lines(self, ret):
        return [
            (
                line.country_id.code,
                line.supply,
                line.dispatch_country_id.code,
                line.rate_type,
                line.rate,
                line.base,
                line.vat,
            )
            for line in ret.line_ids
        ]

    def corrections(self, ret):
        return [
            (line.quarter_name, line.country_id.code, line.vat)
            for line in ret.correction_ids
        ]

    def items(self, move):
        return sorted(
            (item.account_id.code, item.balance)
            for item in move.line_ids
            if item.balance
        )

    def booked_vat(self, companies, start, end):
        """All VAT on OSS taxes in the books, from the journal items alone"""
        self.env.flush_all()
        self.env.cr.execute(
            """
            SELECT COALESCE(-SUM(l.balance), 0)
              FROM account_move_line l JOIN account_move m ON m.id = l.move_id
             WHERE l.company_id IN %s AND m.state = 'posted'
               AND m.date BETWEEN %s AND %s
               AND l.tax_line_id IN (
                   SELECT p.tax_id FROM account_tax_repartition_line p
                     JOIN account_account_tag_account_tax_repartition_line_rel r
                       ON r.account_tax_repartition_line_id = p.id
                    WHERE r.account_account_tag_id = %s)
            """,
            (tuple(companies.ids), start, end, self.env.ref("l10n_eu_oss.tag_oss").id),
        )
        return float(self.env.cr.fetchone()[0])
