# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""A quarter of random invoices with every Dutch tax, and the VAT return, the ICP
declaration and the audit file against the journal items."""

import io
import random
import zipfile
from collections import defaultdict
from datetime import date

from lxml import etree

from odoo import Command
from odoo.tests import tagged

from ..models.odoo_tax_report import odoo_amounts
from .common import DutchBooksCommon

START, END = date(2026, 1, 1), date(2026, 3, 31)


@tagged("post_install", "-at_install")
class TestRandomReturn(DutchBooksCommon):
    def _amounts(self, statement):
        return {
            ln.code: (round(ln.omzet, 2), round(ln.btw, 2)) for ln in statement.line_ids
        }

    def test_turnover_keeps_its_own_sign(self):
        """A correction of the VAT alone is larger than the VAT on the sales"""
        self._book("out_invoice", self.customer_nl, 100, self.tax["btw_21"])
        invoice = self._book("out_refund", self.customer_nl, 90, self.tax["btw_21"])
        repartition = self.tax["btw_21"].invoice_repartition_line_ids.filtered(
            lambda line: line.repartition_type == "tax"
        )
        self.env["account.move"].create(
            {
                "date": date(2026, 2, 1),
                "line_ids": [
                    Command.create(
                        {
                            "account_id": repartition.account_id.id,
                            "tax_repartition_line_id": repartition.id,
                            "tax_tag_ids": [Command.set(repartition.tag_ids.ids)],
                            "balance": 50.0,
                        }
                    ),
                    Command.create(
                        {
                            "account_id": invoice.invoice_line_ids.account_id.id,
                            "balance": -50.0,
                        }
                    ),
                ],
            }
        ).action_post()
        self.assertEqual(self._amounts(self._statement())["1a"], (10.0, -47.9))

    def test_more_returned_than_bought(self):
        self._book("in_refund", self.vendor_de, 100, self.tax["btw_I_21"])
        self.assertEqual(self._amounts(self._statement())["4b"], (-100.0, -21.0))

    def test_random_quarters(self):
        for seed in range(3):
            with self.subTest(seed=seed), self.cr.savepoint() as savepoint:
                self._random_quarter(random.Random(seed))
                self._check_quarter()
                savepoint.rollback()
                self.env.invalidate_all()

    def _random_quarter(self, rng):
        (self.customer_nl | self.vendor_nl).vat = "NL123456782B90"
        # The common test class adds taxes of its own, without a rubriek
        taxes = (
            self.env["account.tax"]
            .search([("company_id", "=", self.company.id)])
            .filtered("invoice_repartition_line_ids.tag_ids")
        )
        usd = self.env.ref("base.USD")
        usd.active = True
        self.env["res.currency.rate"].create(
            {
                "name": "2025-12-01",
                "rate": 1.17,
                "currency_id": usd.id,
                "company_id": self.company.id,
            }
        )
        european = taxes.filtered(
            lambda tax: any(
                name.startswith("3b")
                for name in tax.invoice_repartition_line_ids.tag_ids.mapped("name")
            )
        )
        values = []
        for _n in range(70):
            side = rng.choice(("sale", "purchase"))
            tax = rng.choice(taxes.filtered(lambda t, s=side: t.type_tax_use == s))
            kind = {"sale": "out", "purchase": "in"}[side]
            partner = rng.choice(
                (self.customer_de, self.customer_be)
                if tax in european
                else (self.customer_nl, self.vendor_nl)
            )
            month = rng.randint(1, 4)
            day = date(2026, month, rng.choice((1, 15, 28 if month == 2 else 30)))
            values.append(
                {
                    "move_type": f"{kind}_{rng.choice(('invoice', 'invoice', 'refund'))}",
                    "partner_id": partner.id,
                    "invoice_date": day,
                    "date": day,
                    "fiscal_position_id": False,
                    "currency_id": rng.choice((usd, self.company.currency_id)).id,
                    "invoice_line_ids": [
                        Command.create(
                            {
                                "name": "Sample",
                                "price_unit": round(rng.uniform(0.01, 999), 2),
                                "tax_ids": [Command.set(tax.ids)],
                            }
                        )
                        for _i in range(rng.randint(1, 4))
                    ],
                }
            )
        moves = self.env["account.move"].create(values)
        moves.filtered(lambda _move: rng.random() < 0.9).action_post()

    def _check_quarter(self):
        statement = self._statement()
        found = self._amounts(statement)
        lines = self.env["account.move.line"].search(
            [
                ("company_id", "=", self.company.id),
                ("parent_state", "=", "posted"),
                ("date", ">=", START),
                ("date", "<=", END),
            ]
        )
        expected = defaultdict(lambda: [0.0, 0.0])
        icp = defaultdict(float)
        for line in lines:
            for tag in line.tax_tag_ids:
                code, column = tag.name[:2], tag.name.endswith("(BTW)")
                bought = code in ("2a", "4a", "4b") and not column or code == "5b"
                expected[code][column] += line.balance * (1 if bought else -1)
                if code == "3b":
                    icp[line.partner_id] -= line.balance
        owed = sum(expected[c][1] for c in ("1a", "1b", "1c", "1d", "2a", "4a", "4b"))
        for code, amounts in expected.items():
            for number, amount in enumerate(amounts):
                self.assertAlmostEqual(found[code][number], amount, 2, code)
        self.assertAlmostEqual(found["5a"][1], owed, 2)
        self.assertAlmostEqual(found["5c"][1], owed - expected["5b"][1], 2)
        for icp_line in statement.pan_icp_line_ids:
            self.assertAlmostEqual(
                icp_line.amount_total, icp.pop(icp_line.partner_id), 2
            )
        self.assertFalse({k: v for k, v in icp.items() if round(v, 2)})
        drafts = statement._pan_drafts()
        self.assertEqual("Draft invoices" in statement.pan_check_messages, bool(drafts))
        drafts.button_cancel()
        statement.invalidate_recordset()
        self.assertFalse(statement.pan_check_messages)
        # Odoo's own report says the same
        official, _engine = odoo_amounts(self.env, self.company.ids, START, END)
        for code in ("1a", "1b", "1e", "2a", "3a", "3c", "4a", "4b"):
            self.assertAlmostEqual(
                official[f"NL_VAT_{code}", "base"], found[code][0], 2, code
            )
        # and the VAT in the audit file is the VAT that was booked
        export = self.env["xaf.auditfile.export"].create(
            {"name": "Q1", "date_start": START, "date_end": END}
        )
        export.button_generate()
        self.assertTrue(export.auditfile_success)
        with zipfile.ZipFile(
            io.BytesIO(export._get_auditfile_attachment().raw)
        ) as files:
            root = etree.fromstring(files.read(files.namelist()[0]))
        ns = {"x": root.nsmap[None]}
        per_tax = defaultdict(float)
        for vat in root.iterfind(".//x:vat", ns):
            sign = 1 if vat.findtext("x:vatAmntTp", namespaces=ns) == "D" else -1
            per_tax[int(vat.findtext("x:vatID", namespaces=ns))] += sign * float(
                vat.findtext("x:vatAmnt", namespaces=ns)
            )
        booked = defaultdict(float)
        for line in lines:
            if line.tax_repartition_line_id.factor_percent > 0:
                booked[line.tax_line_id.id] += line.balance
        for tax in set(per_tax) | set(booked):
            self.assertAlmostEqual(per_tax[tax], booked[tax], 2)
