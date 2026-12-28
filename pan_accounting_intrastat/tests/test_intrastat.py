# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from odoo import Command
from odoo.exceptions import UserError
from odoo.tests import Form, tagged

from .common import FEB, MAR, IntrastatCommon


def cents(amount):
    return float(Decimal(amount).quantize(Decimal("0.01"), ROUND_HALF_UP))


@tagged("post_install", "-at_install")
class TestIntrastat(IntrastatCommon):
    def test_dispatches_and_arrivals(self):
        self._invoice(
            "out_invoice", self.german, [(self.lamp, 4, 50), (self.phone, 3, 200)]
        )
        self._invoice(
            "out_invoice", self.german, [(self.lamp, 2, 50.55), (self.service, 1, 999)]
        )
        self._invoice("out_invoice", self.belgian, [(self.lamp, 1, 50)])
        self._invoice("in_invoice", self.belgian, [(self.phone, 10, 120)])
        self._invoice("out_invoice", self.german, [(self.lamp, 1, 50)], post=False)
        self._invoice("out_invoice", self.german, [(self.lamp, 1, 50)], MAR)
        declaration = self._declaration()
        declaration.draft2confirmed()
        self.assertEqual(
            self._rows(declaration),
            [
                ("85171300", "DE", "11", "DE123456788", 0.6, 3, 600.0),
                ("94051140", "BE", "11", "BE0477472701", 2.5, 0, 50.0),
                # 4 x 50 + 2 x 50.55, 6 lamps of 2.5 kg
                ("94051140", "DE", "11", "DE123456788", 15.0, 0, 301.1),
            ],
        )
        self.assertFalse(self._messages(declaration))
        arrivals = self._declaration("arrivals")
        arrivals.draft2confirmed()
        self.assertEqual(
            self._rows(arrivals), [("85171300", "BE", "11", "", 2.0, 10, 1200.0)]
        )
        self.env.cr.execute(
            """SELECT -SUM(l.balance) FROM account_move_line l
                JOIN account_move m ON m.id = l.move_id
                JOIN res_partner p ON p.id = m.partner_id
                JOIN res_country c ON c.id = p.country_id
                JOIN product_product v ON v.id = l.product_id
                JOIN product_template t ON t.id = v.product_tmpl_id
               WHERE m.state = 'posted' AND m.move_type = 'out_invoice'
                 AND m.company_id = %s AND m.date BETWEEN %s AND %s
                 AND t.type = 'consu' AND c.code != 'NL'""",
            [self.company.id, date(2026, 2, 1), date(2026, 2, 28)],
        )
        self.assertAlmostEqual(
            sum(declaration.declaration_line_ids.mapped("amount_company_currency")),
            float(self.env.cr.fetchone()[0]),
        )

    def test_twice_the_same(self):
        self._invoice("out_invoice", self.german, [(self.lamp, 4, 50)])
        declaration = self._declaration()
        declaration.action_gather()
        self.assertEqual(len(declaration.computation_line_ids), 1)
        self.env.flush_all()
        self.cr.precommit.run()
        logged = declaration.message_ids.sudo().tracking_value_ids.field_id
        self.assertNotIn("action", logged.mapped("name"))
        declaration.write({"computation_line_ids": [Command.create(self._by_hand())]})
        self.env["res.lang"]._activate_lang("nl_NL")
        declaration.with_context(lang="nl_NL").action_gather()
        self.assertIn(
            "Regels opgehaald uit de facturen", declaration.message_ids[:1].body
        )
        self.assertEqual(len(declaration.computation_line_ids), 2)
        by_hand = declaration.computation_line_ids.filtered("pan_manual")
        self.assertEqual(by_hand.pan_statistical_value, 70)

    def _by_hand(self):
        return {
            "partner_id": self.belgian.id,
            "src_dest_country_id": self.belgian.country_id.id,
            "hs_code_id": self.code.id,
            "weight": 3,
            "amount_company_currency": 70,
            "transaction_id": self.env.ref(
                "intrastat_product.intrastat_transaction_11"
            ).id,
            "transport_id": self.road.id,
            "product_origin_country_id": self.env.ref("base.nl").id,
        }

    def test_nothing_this_month(self):
        """An empty month is declared too, and a late invoice brings it back"""
        declaration = self._declaration()
        self.assertEqual(declaration.action, "nihil")
        self._invoice("out_invoice", self.german, [(self.lamp, 4, 50)])
        declaration.action_gather()
        self.assertEqual(declaration.action, "replace")
        self.assertEqual(len(declaration.computation_line_ids), 1)

    def test_other_currency(self):
        usd = self.env.ref("base.USD")
        usd.active = True
        self.env["res.currency.rate"].search([("currency_id", "=", usd.id)]).unlink()
        self.env["res.currency.rate"].create(
            {
                "currency_id": usd.id,
                "company_id": self.company.id,
                "name": FEB,
                "rate": 1.17,
            }
        )
        self._invoice(
            "out_invoice", self.german, [(self.lamp, 3, 33.33)], currency_id=usd.id
        )
        declaration = self._declaration()
        self.assertEqual(
            declaration.computation_line_ids.amount_company_currency,
            cents(Decimal("99.99") / Decimal("1.17")),
        )

    def test_delivery_costs(self):
        """Spread by value, to the cent; in the value only if the company says so"""
        lines = [(self.lamp, 1, 10), (self.lamp, 1, 10), (self.phone, 1, 10)]
        self._invoice("out_invoice", self.german, [*lines, (self.freight, 1, 10)])
        declaration = self._declaration()
        found = declaration.computation_line_ids
        self.assertEqual(sum(found.mapped("amount_company_currency")), 30)
        self.assertEqual(
            sorted(found.mapped("pan_statistical_value")), [13.33, 13.33, 13.34]
        )
        self.company.intrastat_accessory_costs = True
        declaration.action_gather()
        declaration.draft2confirmed()
        total = sum(declaration.declaration_line_ids.mapped("amount_company_currency"))
        self.assertAlmostEqual(total, 40)

    def test_discount_line(self):
        """10% off everything: the goods get their part of it, the advice the rest"""
        discount = self.env["product.product"].create(
            {"name": "Discount", "type": "service"}
        )
        self._invoice(
            "out_invoice",
            self.german,
            [
                (self.lamp, 1, 100),
                (self.phone, 1, 200),
                (self.service, 1, 100),
                (discount, 1, -40),
            ],
        )
        found = self._declaration().computation_line_ids
        self.assertEqual(sorted(found.mapped("amount_company_currency")), [90, 180])

    def test_supplementary_units_are_rounded(self):
        """The OCA makes 2 of 2.7, and 0 of 0.4"""
        self._invoice("out_invoice", self.german, [(self.phone, 2.7, 100)])
        self._invoice("out_invoice", self.belgian, [(self.phone, 0.4, 100)])
        declaration = self._declaration()
        declaration.draft2confirmed()
        self.assertEqual(
            sorted(declaration.declaration_line_ids.mapped("suppl_unit_qty")), [1, 3]
        )

    def test_square_meters(self):
        unit = self.env.ref("intrastat_product.intrastat_unit_m2")
        self.assertEqual(unit.uom_id, self.env.ref("uom.product_uom_square_meter"))

    def test_goods_returned(self):
        """The other way, in the month of the credit note, with nature 21"""
        invoice = self._invoice("out_invoice", self.german, [(self.lamp, 4, 50)])
        refund = self._refund(invoice, 1, MAR)
        arrivals = self._declaration("arrivals", MAR)
        self.assertIn(
            "Credit note: were the goods returned, or is it the price?",
            self._messages(arrivals),
        )
        refund.pan_intrastat_refund = "return"
        arrivals.action_gather()
        self.assertFalse(self._messages(arrivals))
        arrivals.draft2confirmed()
        self.assertEqual(
            self._rows(arrivals), [("94051140", "DE", "21", "", 2.5, 0, 50.0)]
        )
        for day in (FEB, MAR):
            values = self._declaration("dispatches", day).computation_line_ids
            self.assertEqual(
                sum(values.mapped("amount_company_currency")), 200 * (day == FEB)
            )

    def _refund(self, invoice, quantity, day, price=None, **vals):
        refund = invoice._reverse_moves([{"invoice_date": day, "date": day, **vals}])
        line = refund.invoice_line_ids
        line.quantity = quantity
        if price is not None:
            line.price_unit = price
        refund.action_post()
        return refund

    def test_vendor_return(self):
        bill = self._invoice("in_invoice", self.belgian, [(self.phone, 10, 120)])
        self._refund(bill, 2, FEB, pan_intrastat_refund="return")
        dispatches = self._declaration()
        dispatches.draft2confirmed()
        self.assertEqual(
            self._rows(dispatches),
            [("85171300", "BE", "21", "BE0477472701", 0.4, 2, 240.0)],
        )

    def test_lower_price(self):
        """Off the month of the invoice, without weight; the later month has nothing"""
        invoice = self._invoice("out_invoice", self.german, [(self.lamp, 4, 50)])
        self._refund(invoice, 1, MAR, 30, pan_intrastat_refund="price")
        declaration = self._declaration()
        declaration.draft2confirmed()
        self.assertEqual(
            self._rows(declaration),
            [("94051140", "DE", "11", "DE123456788", 10.0, 0, 170.0)],
        )
        self.assertFalse(self._declaration("dispatches", MAR).computation_line_ids)
        self.assertFalse(self._declaration("arrivals", MAR).computation_line_ids)

    def test_not_delivered(self):
        invoice = self._invoice("out_invoice", self.german, [(self.lamp, 4, 50)])
        self._refund(invoice, 1, MAR, pan_intrastat_refund="cancel")
        declaration = self._declaration()
        declaration.draft2confirmed()
        self.assertEqual(
            self._rows(declaration),
            [("94051140", "DE", "11", "DE123456788", 7.5, 0, 150.0)],
        )

    def test_taken_back_in_full(self):
        invoice = self._invoice("out_invoice", self.german, [(self.phone, 4, 50)])
        self._refund(invoice, 4, MAR, pan_intrastat_refund="cancel")
        declaration = self._declaration()
        self.assertFalse(self._messages(declaration))
        declaration.draft2confirmed()
        self.assertFalse(declaration.declaration_line_ids)

    def test_nothing_left_of_the_price(self):
        invoice = self._invoice("out_invoice", self.german, [(self.lamp, 4, 50)])
        self._refund(invoice, 4, MAR, pan_intrastat_refund="price")
        self.assertEqual(self._messages(self._declaration(), True), ["No value"])

    def test_lower_price_without_the_goods(self):
        self._invoice(
            "out_refund",
            self.german,
            [(self.lamp, 1, 30)],
            pan_intrastat_refund="price",
        )
        declaration = self._declaration()
        self.assertEqual(
            self._messages(declaration, True), ["Less than zero after the credit note"]
        )
        with self.assertRaises(UserError):
            declaration.draft2confirmed()

    def test_triangular(self):
        """The customer has the goods sent to its own customer in Belgium: the number of
        who gets them. In between: not in Intrastat at all."""
        invoice = self._invoice(
            "out_invoice",
            self.german,
            [(self.lamp, 1, 50)],
            partner_shipping_id=self.belgian.id,
        )
        line = self._declaration().computation_line_ids
        self.assertEqual((line.src_dest_country_code, line.vat), ("BE", "BE0477472701"))
        self.belgian.vat = False
        declaration = self._declaration(revision=2)
        self.assertFalse(declaration.computation_line_ids.vat)
        self.assertEqual(self._messages(declaration), ["No VAT number in BE"])
        invoice.pan_intrastat_skip = True
        declaration.action_gather()
        self.assertFalse(declaration.computation_line_ids)

    def test_northern_ireland(self):
        kingdom = {"country": "uk", "vat": False}
        belfast = self._partner("Belfast Ltd", **kingdom, zip="BT1 5GS")
        london = self._partner("London Ltd", **kingdom, zip="EC1A 1BB")
        numbered = self._partner("Derry Ltd", **kingdom)
        numbered.with_context(no_vat_validation=True).vat = "XI110305878"
        xi = self.env["res.country"].search([("code", "=", "XI")])
        own_country = self._partner("Newry Ltd", "uk", False, country_id=xi.id)
        old = self._partner("Old number Ltd", **kingdom, zip="BT2 7AA")
        old.with_context(no_vat_validation=True).vat = "GB110305878"
        for partner in (belfast, london, numbered, own_country, old):
            self._invoice("out_invoice", partner, [(self.lamp, 1, 50)])
        lines = self._declaration().computation_line_ids
        self.assertEqual(lines.partner_id, belfast | numbered | own_country | old)
        self.assertEqual(set(lines.mapped("src_dest_country_code")), {"XI"})
        numbers = {line.partner_id: line.vat for line in lines}
        self.assertEqual(numbers[numbered], "XI110305878")
        self.assertFalse(numbers[old])

    def test_greece(self):
        greek = self._partner("Athena AE", "gr", "EL123456783")
        self._invoice("out_invoice", greek, [(self.lamp, 1, 50)])
        self.assertEqual(self._declaration().computation_line_ids.vat, "EL123456783")

    def test_private_person(self):
        self._invoice("out_invoice", self.person, [(self.lamp, 1, 50)])
        declaration = self._declaration()
        self.assertEqual(declaration.computation_line_ids.transaction_code, "12")
        self.assertFalse(self._messages(declaration))

    def test_nature_on_the_invoice(self):
        own = self.env.ref("intrastat_product.intrastat_transaction_41")
        self._invoice(
            "out_invoice",
            self.german,
            [(self.lamp, 1, 50)],
            intrastat_transaction_id=own.id,
        )
        self.assertEqual(self._declaration().computation_line_ids.transaction_id, own)

    def test_incoterm(self):
        incoterm = self.env.ref("account.incoterm_DAP")
        self._invoice(
            "out_invoice",
            self.german,
            [(self.lamp, 1, 50)],
            invoice_incoterm_id=incoterm.id,
        )
        self._invoice("out_invoice", self.german, [(self.lamp, 1, 50)])
        declaration = self._declaration()
        declaration.draft2confirmed()
        self.assertEqual(len(declaration.declaration_line_ids), 2)
        self.assertEqual(declaration.declaration_line_ids.incoterm_id, incoterm)

    def test_what_is_missing(self):
        nothing = self.env["product.product"].create({"name": "Vase", "type": "consu"})
        bare = self._product("Bare", self.code, 0, "nl")
        bare.origin_country_id = False
        short = self._product(
            "Short", self.env["hs.code"].create({"local_code": "940511"}), 1, "nl"
        )
        liter = self.code_units.copy(
            {
                "local_code": "22042111",
                "intrastat_unit_id": self.env.ref(
                    "intrastat_product.intrastat_unit_l"
                ).id,
            }
        )
        wine = self._product("Wine", liter, 1, "fr")
        invoice = self._invoice(
            "out_invoice",
            self.german,
            [(product, 1, 10) for product in (nothing, bare, short, wine)],
        )
        invoice.button_draft()
        invoice.invoice_line_ids = [
            Command.create({"name": "Free text", "price_unit": 5, "tax_ids": []})
        ]
        invoice.action_post()
        self.company.intrastat_transport_id = False
        declaration = self._declaration()
        found = {
            (check.record, check.message)
            for check in declaration.pan_check_ids
            if check.blocking
        }
        transport = "No transport mode, also not in the settings"
        self.assertEqual(
            found,
            {
                (nothing, "No commodity code"),
                (bare, "No weight"),
                (bare, "No country of origin"),
                (short.hs_code_id, "Commodity code is not 8 digits"),
                (wine, "No quantity in l: is it linked to a unit of measure?"),
                (invoice, transport),
            },
        )
        self.assertEqual(
            self._messages(declaration, False),
            ["Line without a product: are these goods?"],
        )
        action = declaration.pan_check_ids[0].action_open()
        self.assertEqual(action["res_id"], declaration.pan_check_ids[0].record.id)
        with self.assertRaisesRegex(UserError, "Vase"):
            declaration.draft2confirmed()
        self.company.intrastat_transport_id = self.road
        nothing.write(
            {
                "hs_code_id": self.code.id,
                "weight": 1,
                "origin_country_id": self.env.ref("base.nl").id,
            }
        )
        bare.write({"weight": 1, "origin_country_id": self.env.ref("base.nl").id})
        short.hs_code_id = self.code
        wine.hs_code_id = self.code
        declaration.action_gather()
        self.assertFalse(self._messages(declaration, True))
        declaration.draft2confirmed()
        self.assertEqual(declaration.total_amount, 40)

    def test_invalid_vat_does_not_stop_the_lines(self):
        self.german.with_context(no_vat_validation=True).vat = "DE999"
        self._invoice("out_invoice", self.german, [(self.lamp, 1, 50)])
        declaration = self._declaration()
        self.assertEqual(len(declaration.computation_line_ids), 1)
        self.assertEqual(self._messages(declaration), ["VAT number is not valid"])

    def test_done_is_locked(self):
        self._invoice("out_invoice", self.german, [(self.lamp, 4, 50)])
        declaration = self._declaration(gather=False)
        with self.assertRaises(UserError):
            declaration.draft2confirmed()
        declaration.action_gather()
        with self.assertRaises(UserError):
            declaration.confirmed2done()
        declaration.draft2confirmed()
        declaration.confirmed2done()
        for change in (
            lambda: declaration.write({"month": "03"}),
            lambda: declaration.action_gather(),
            lambda: declaration.computation_line_ids.write({"weight": 1}),
            lambda: declaration.computation_line_ids.unlink(),
            lambda: declaration.declaration_line_ids.write({"weight": 1}),
            lambda: declaration.declaration_line_ids.unlink(),
            lambda: declaration.write(
                {"computation_line_ids": [Command.create(self._by_hand())]}
            ),
            lambda: declaration.unlink(),
        ):
            with self.assertRaises(UserError), self.cr.savepoint():
                change()
        declaration.back2draft()
        self.assertFalse(declaration.declaration_line_ids)
        self.assertFalse(declaration.pan_date_done)
        declaration.unlink()

    def test_correction(self):
        """A late invoice and a lower price after February went out"""
        # A country may have an amount below which it wants no correction
        self.patch(
            type(self.env["intrastat.product.declaration"]),
            "_pan_correction_from",
            lambda declaration: 0,
        )
        invoice = self._invoice("out_invoice", self.german, [(self.lamp, 4, 50)])
        declaration = self._declaration()
        declaration.write({"computation_line_ids": [Command.create(self._by_hand())]})
        declaration.draft2confirmed()
        declaration.confirmed2done()
        self.assertFalse(declaration.pan_changed)
        self._invoice("out_invoice", self.belgian, [(self.lamp, 1, 50)])
        self._refund(invoice, 1, MAR, 30, pan_intrastat_refund="price")
        declaration.invalidate_recordset()
        self.assertTrue(declaration.pan_changed)
        self.assertEqual(declaration.pan_change, 20)
        march = self._declaration("dispatches", MAR)
        self.assertEqual(march.pan_check_ids.record, declaration)
        self.assertIn("2026-02 changed by", march.pan_check_ids.message)
        correction = self.env["intrastat.product.declaration"].browse(
            declaration.action_pan_correct()["res_id"]
        )
        self.assertEqual((correction.revision, correction.state), (2, "draft"))
        # 4 x 50 - 30, 50 and the 70 by hand
        total = sum(correction.computation_line_ids.mapped("amount_company_currency"))
        self.assertEqual(total, 290)
        with self.assertRaises(UserError):
            declaration.back2draft()
        with self.assertRaises(UserError):
            declaration.action_pan_correct()
        correction.draft2confirmed()
        correction.confirmed2done()
        self.assertFalse(correction.pan_changed)
        march.action_gather()
        self.assertFalse(march.pan_check_ids)

    def test_lock_date(self):
        """A declaration reads the books, it writes nothing in them"""
        self._invoice("out_invoice", self.german, [(self.lamp, 4, 50)])
        self.company.fiscalyear_lock_date = date(2026, 2, 28)
        self.assertEqual(self._done().total_amount, 200)

    def test_running_total(self):
        """By calendar year, also when the financial year is another"""
        self.company.write({"fiscalyear_last_month": "6", "fiscalyear_last_day": 30})
        self._invoice(
            "out_invoice", self.german, [(self.lamp, 1, 60)], date(2025, 12, 31)
        )
        self._invoice("out_invoice", self.german, [(self.lamp, 4, 50)])
        self._invoice("out_invoice", self.german, [(self.lamp, 1, 30)], MAR)
        self._invoice("in_invoice", self.belgian, [(self.phone, 1, 120)], MAR)
        form = Form(self.env["pan.intrastat.year"].with_company(self.company))
        form.year = 2026
        year = form.save()
        months = {line.month.month: line for line in year.line_ids}
        self.assertEqual(len(months), 12)
        self.assertEqual(months[2].dispatches, 200)
        self.assertEqual(months[3].dispatches_total, 230)
        self.assertEqual(months[12].arrivals_total, 120)
        rows = {row.declaration_type: row for row in year.threshold_ids}
        self.assertEqual(
            (rows["dispatches"].last_year, rows["dispatches"].this_year), (60, 230)
        )
        self.assertEqual(rows["dispatches"].state, "letter")
        Threshold = self.env["pan.intrastat.threshold"]
        own = {
            "country_id": self.company.country_id.id,
            "declaration_type": "dispatches",
            "source": "Test",
        }
        Threshold.create({**own, "date_from": date(2026, 2, 1), "amount": 230})
        year._compute_lines()
        rows = year.threshold_ids.filtered(
            lambda row: row.declaration_type == "dispatches"
        )
        self.assertEqual(rows.state, "below")
        Threshold.create({**own, "date_from": date(2026, 3, 1), "amount": 229.99})
        Threshold.create({**own, "date_from": date(2027, 1, 1), "amount": 9999})
        year._compute_lines()
        rows = year.threshold_ids.filtered(
            lambda row: row.declaration_type == "dispatches"
        )
        self.assertEqual((rows.state, rows.amount), ("above", 229.99))

    def test_invoices_without_goods_cost_nothing(self):
        """Twenty thousand of them took sixteen thousand queries"""
        Move = self.env["account.move"]
        year = (self.company, date(2026, 1, 1), date(2026, 12, 31))
        self._invoice("out_invoice", self.german, [(self.lamp, 1, 60)])

        def queries():
            # The second time: another app may empty the caches of rights and settings when
            # an invoice is made.
            for _time in range(2):
                self.env.flush_all()
                self.env.invalidate_all()
                before = self.env.cr.sql_log_count
                self.assertEqual(len(list(Move._pan_intrastat_collect(*year))), 1)
            return self.env.cr.sql_log_count - before

        before = queries()
        for _number in range(8):
            partner = self._partner("Another", "de", False)
            self._invoice("out_invoice", partner, [(self.service, 1, 60)])
        self.assertLessEqual(queries(), before)

    def test_pdf_and_spreadsheet(self):
        self._invoice("out_invoice", self.german, [(self.lamp, 4, 50)])
        declaration = self._done()
        Report = self.env["ir.actions.report"]
        html, _type = Report._render_qweb_html(
            "pan_accounting_intrastat.report_declaration", declaration.ids
        )
        self.assertIn("94051140", html.decode())
        self.assertIn("DE123456788", html.decode())
        content, kind = Report._render_xlsx(
            "intrastat_product.intrastat_product_xlsx_report", declaration.ids, {}
        )
        self.assertEqual(kind, "xlsx")
        self.assertTrue(content.startswith(b"PK"))
