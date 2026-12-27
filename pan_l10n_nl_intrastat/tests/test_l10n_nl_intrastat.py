# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

import base64
import io

import openpyxl

from odoo.exceptions import UserError
from odoo.tests import new_test_user, tagged

from odoo.addons.pan_accounting_intrastat.tests.common import (
    FEB,
    MAR,
    IntrastatCommon,
)

# Copied by hand from row 1 of the sheet "Velden" of the two templates of the CBS, not
# from the module: https://www.cbs.nl/-/media/cbsvooruwbedrijf/internationale-handel-in-goederen/intrahandel-icl-voorbeeldsjabloon.xlsx
ICL = (
    "Partner ID|Land van herkomst/ bestemming|Land van oorsprong|Transactie|Vervoerswijze|"
    "Leveringsvoorwaarden|Goederencode|Nettogewicht |Bijzondere maatstaf|Factuurwaarde|"
    "Factuurvaluta|Factuurwaarde vreemde valuta|Eigen administratienummer"
).split("|")


@tagged("post_install", "-at_install")
class TestDutchIntrastat(IntrastatCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        chart = cls.env["account.chart.template"].with_company(cls.company)
        cls.tax = {
            key: chart.ref(f"btw_{key}")
            for key in (
                "X0_producten",
                "X0_diensten",
                "X0_ABC_levering",
                "I_21",
                "I_21_d",
                "21",
            )
        }

    def _sheet(self, declaration):
        content = base64.b64decode(declaration.xml_attachment_datas)
        workbook = openpyxl.load_workbook(io.BytesIO(content))
        self.assertEqual(workbook.sheetnames, ["Velden"])
        return [list(row) for row in workbook["Velden"].iter_rows(values_only=True)]

    def _taxed(self, move_type, partner, lines, day=FEB, **vals):
        """lines: (product, quantity, price, tax)"""
        move = self._invoice(
            move_type, partner, [line[:3] for line in lines], day, post=False, **vals
        )
        for line, (_product, _quantity, _price, tax) in zip(
            move.invoice_line_ids, lines, strict=True
        ):
            line.tax_ids = self.tax.get(tax, self.env["account.tax"])
        move.action_post()
        return move

    def _compare(self, declarations):
        comparison = self.env["pan.l10n.nl.intrastat.vat"].browse(
            declarations.action_pan_l10n_nl_vat()["res_id"]
        )
        self.assertAlmostEqual(
            sum(comparison.line_ids.mapped("amount_difference")),
            comparison.amount_difference,
        )
        return comparison

    def _reasons(self, comparison):
        return {
            (line.reason, line.move_id): round(line.amount_difference, 2)
            for line in comparison.line_ids
        }

    def test_dispatches_file(self):
        greek = self._partner("Athena AE", "gr", "EL123456783")
        serbian = self._product("Serbian lamp", self.code, 0.1, "rs")
        incoterm = self.env.ref("account.incoterm_DAP")
        self._invoice("out_invoice", greek, [(serbian, 1, 10.49)])
        self._invoice("out_invoice", self.person, [(self.lamp, 1, 50.5)])
        self._invoice(
            "out_invoice",
            self.german,
            [(self.phone, 3, 200)],
            invoice_incoterm_id=incoterm.id,
        )
        declaration = self._declaration()
        declaration.draft2confirmed()
        self.assertEqual(declaration.xml_attachment_name, "2026-02_dispatches_1.xlsx")
        head, *rows = self._sheet(declaration)
        self.assertEqual(head, ICL)
        # 0.1 kg is 1, 2.5 kg is 3, 0.6 kg is 1; EUR 10.49 is 10, EUR 50.50 is 51
        self.assertEqual(
            sorted(rows),
            sorted(
                [
                    [
                        "EL123456783",
                        "GR",
                        "XS",
                        "11",
                        "3",
                        None,
                        "94051140",
                        1,
                        None,
                        10,
                        None,
                        None,
                        None,
                    ],
                    [
                        "QV999999999999",
                        "DE",
                        "NL",
                        "12",
                        "3",
                        None,
                        "94051140",
                        3,
                        None,
                        51,
                        None,
                        None,
                        None,
                    ],
                    [
                        "DE123456788",
                        "DE",
                        "CN",
                        "11",
                        "3",
                        "DAP",
                        "85171300",
                        1,
                        3,
                        600,
                        None,
                        None,
                        None,
                    ],
                ]
            ),
        )
        attachment = declaration.xml_attachment_id
        declaration.confirmed2done()
        self.assertEqual(declaration.xml_attachment_id, attachment)

    def test_arrivals_file(self):
        self._invoice("in_invoice", self.belgian, [(self.phone, 10, 120)])
        declaration = self._done("arrivals")
        head, *rows = self._sheet(declaration)
        self.assertEqual(head, ICL[1:])
        self.assertEqual(
            rows,
            [["BE", "CN", "11", "3", None, "85171300", 2, 10, 1200, None, None, None]],
        )

    def test_nothing_to_send(self):
        self.assertFalse(self._done().xml_attachment_id)

    def test_other_country_has_no_file(self):
        self._invoice("out_invoice", self.belgian, [(self.lamp, 1, 50)])
        declaration = self._declaration()
        self.company.partner_id.country_id = self.env.ref("base.de")
        self.company.account_fiscal_country_id = self.env.ref("base.nl")
        declaration.invalidate_recordset()
        self.assertFalse(declaration.pan_l10n_nl)
        declaration.draft2confirmed()
        self.assertFalse(declaration.xml_attachment_id)

    def test_small_change(self):
        """Only a change of EUR 25,000 or more has to go to the CBS"""
        self._invoice("out_invoice", self.german, [(self.lamp, 1, 50)])
        february = self._done()
        self._invoice("out_invoice", self.german, [(self.lamp, 1, 24999.99)])
        march = self._declaration("dispatches", MAR)
        self.assertFalse(march.pan_check_ids)
        self._invoice("out_invoice", self.german, [(self.lamp, 1, 0.01)])
        february.invalidate_recordset()
        march.action_gather()
        self.assertEqual(len(march.pan_check_ids), 1)

    def test_compare_3b(self):
        invoice = self._taxed(
            "out_invoice",
            self.german,
            [
                (self.lamp, 4, 50, "X0_producten"),
                (self.freight, 1, 15, "X0_producten"),
                (self.service, 1, 99, "X0_diensten"),
            ],
        )
        vase = self.env["product.product"].create({"name": "Vase", "type": "consu"})
        missing = self._taxed(
            "out_invoice", self.german, [(vase, 1, 70, "X0_producten")]
        )
        abc = self._taxed(
            "out_invoice",
            self.german,
            [(self.lamp, 1, 40, "X0_ABC_levering")],
            pan_intrastat_skip=True,
        )
        sold = self._taxed("out_invoice", self.person, [(self.lamp, 1, 60, "21")])
        returned = self._taxed(
            "out_refund",
            self.german,
            [(self.lamp, 1, 50, "X0_producten")],
            pan_intrastat_refund="return",
        )
        comparison = self._compare(self._declaration())
        # 200 + 15 + 70 + 40 - 50, and 200 + 60 over the border
        self.assertEqual(comparison.amount_vat, 275)
        self.assertEqual(comparison.amount_intrastat, 260)
        self.assertEqual(
            self._reasons(comparison),
            {
                ("costs", invoice): 15,
                ("missing", missing): 70,
                ("triangular", abc): 40,
                ("tax", sold): -60,
                ("return", returned): -50,
            },
        )
        self.env.cr.execute(
            """SELECT -SUM(l.balance) FROM account_move_line l
                JOIN account_account_tag_account_move_line_rel r ON r.account_move_line_id = l.id
                JOIN account_account_tag t ON t.id = r.account_account_tag_id
               WHERE t.name->>'en_US' IN ('3bg (omzet)', '3bt (omzet)')
                 AND l.parent_state = 'posted' AND l.company_id = %s""",
            [self.company.id],
        )
        self.assertAlmostEqual(float(self.env.cr.fetchone()[0]), 275)

    def test_compare_4b(self):
        bill = self._taxed(
            "in_invoice",
            self.belgian,
            [(self.phone, 10, 120, "I_21"), (self.service, 1, 300, "I_21_d")],
        )
        comparison = self._compare(self._declaration("arrivals"))
        self.assertEqual(
            (comparison.amount_vat, comparison.amount_intrastat), (1500, 1200)
        )
        self.assertEqual(self._reasons(comparison), {("service", bill): 300})

    def test_compare_quarter(self):
        """A lower price in March is in Intrastat of February: gone over the two months"""
        invoice = self._taxed(
            "out_invoice", self.german, [(self.lamp, 4, 50, "X0_producten")]
        )
        refund = invoice._reverse_moves(
            [{"invoice_date": MAR, "date": MAR, "pan_intrastat_refund": "price"}]
        )
        refund.invoice_line_ids.write({"quantity": 1, "price_unit": 30})
        refund.action_post()
        february, march = self._declaration(), self._declaration("dispatches", MAR)
        self.assertEqual(
            self._reasons(self._compare(february)), {("month", refund): 30}
        )
        self.assertEqual(self._reasons(self._compare(march)), {("month", refund): -30})
        both = self._compare(february | march)
        self.assertEqual((both.amount_vat, both.amount_difference), (170, 0))
        self.assertFalse(both.line_ids)
        with self.assertRaises(UserError):
            (february | self._declaration("arrivals")).action_pan_l10n_nl_vat()

    def test_reader(self):
        self._taxed("out_invoice", self.german, [(self.lamp, 4, 50, "X0_producten")])
        declaration = self._declaration()
        reader = new_test_user(
            self.env,
            "intrastat reader",
            "base.group_user,account.group_account_readonly",
            company_id=self.company.id,
        )
        action = declaration.with_user(reader).action_pan_l10n_nl_vat()
        comparison = (
            self.env["pan.l10n.nl.intrastat.vat"]
            .with_user(reader)
            .browse(action["res_id"])
        )
        self.assertEqual(comparison.amount_vat, 200)
