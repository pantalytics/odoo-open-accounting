# Copyright 2026 Pantalytics B.V.
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

import random
import runpy
from datetime import date
from decimal import Decimal
from io import BytesIO
from zipfile import ZipFile

from lxml import etree

from odoo import Command
from odoo.tests import tagged
from odoo.tools import file_path, mute_logger

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

from ..models.xaf_4_0 import NAMESPACE

NS = {"a": NAMESPACE}


@tagged("post_install_l10n", "post_install", "-at_install")
class TestXaf40(AccountTestInvoicingCommon):
    chart_template = "nl"

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        cls.company.write(
            {"vat": "NL123456782B90", "company_registry": "12345678", "city": "Delft"}
        )
        cls.usd = cls.env.ref("base.USD")
        cls.usd.active = True
        cls.env["res.currency.rate"].create(
            {
                "name": "2024-01-01",
                "rate": 1.25,
                "currency_id": cls.usd.id,
                "company_id": cls.company.id,
            }
        )

    def _invoice(self, day, amounts, move_type="out_invoice", taxes=None, **vals):
        sale = move_type.startswith("out")
        account = self.company_data[
            "default_account_revenue" if sale else "default_account_expense"
        ]
        if taxes is None:
            taxes = self.company_data[f"default_tax_{'sale' if sale else 'purchase'}"]
        move = self.env["account.move"].create(
            {
                "move_type": move_type,
                "partner_id": self.partner_a.id,
                "invoice_date": day,
                "date": day,
                "invoice_line_ids": [
                    Command.create(
                        {
                            "name": "Work",
                            "price_unit": amount,
                            "account_id": account.id,
                            "tax_ids": taxes.ids,
                        }
                    )
                    for amount in amounts
                ],
                **vals,
            }
        )
        move.action_post()
        return move

    def _entry(self, day, *lines, **vals):
        move = self.env["account.move"].create(
            {
                "date": day,
                "line_ids": [
                    Command.create(
                        {
                            "account_id": account.id,
                            "balance": amount,
                            "name": "/",
                            **more,
                        }
                    )
                    for account, amount, more in lines
                ],
                **vals,
            }
        )
        move.action_post()
        return move

    def _export(self, start="2026-01-01", end="2026-12-31", **vals):
        record = self.env["xaf.auditfile.export"].create(
            {"name": "A", "date_start": start, "date_end": end, **vals}
        )
        record.button_generate()
        self.assertTrue(record.auditfile_success, record.message_ids[:1].body)
        with ZipFile(BytesIO(record._get_auditfile_attachment().raw)) as files:
            root = etree.fromstring(files.read(files.namelist()[-1]))
        schema = "l10n_nl_xaf_auditfile_export/data/XmlAuditfileFinancieel4.0.xsd"
        etree.XMLSchema(etree.parse(file_path(schema))).assertValid(root)
        self._check_rules(root)
        return root

    def _texts(self, node, path):
        return [n.text or "" for n in node.xpath(path, namespaces=NS)]

    def _sums(self, node, path):
        sums = {"D": Decimal(0), "C": Decimal(0)}
        for line in node.xpath(path, namespaces=NS):
            amount = Decimal(line.findtext("a:amnt", namespaces=NS))
            self.assertGreaterEqual(amount, 0)
            sums[line.findtext("a:amntTp", namespaces=NS)] += amount
        return sums

    def _check_rules(self, root):
        """The consistency rules of the functional specification: [0001] to [0010]"""
        for path in ("//a:custSupID[../a:custSupName]", "//a:ledgerAccount/a:accID"):
            ids = self._texts(root, path)
            self.assertEqual(len(ids), len(set(ids)), path)
            self.assertTrue(all(ids), path)
        for block, lines in (("openingBalance", "obLine"), ("transactions", "trLine")):
            sums = self._sums(root, f"//a:{block}//a:{lines}")
            totals = [
                Decimal(self._texts(root, f"//a:{block}/a:total{side}")[0])
                for side in ("Debit", "Credit")
            ]
            self.assertEqual([sums["D"], sums["C"]], totals, block)
            self.assertEqual(*totals, block)
            self.assertEqual(
                int(self._texts(root, f"//a:{block}/a:linesCount")[0]),
                len(root.xpath(f"//a:{block}//a:{lines}", namespaces=NS)),
            )
        for move in root.xpath("//a:transaction", namespaces=NS):
            sums = self._sums(move, "a:trLine")
            self.assertEqual(sums["D"], sums["C"])
        # what an entry refers to is in the lists
        for used, known in (
            ("//a:trLine/a:accID|//a:obLine/a:accID", "//a:ledgerAccount/a:accID"),
            ("//a:trLine/a:custSupID", "//a:customerSupplier/a:custSupID"),
            ("//a:trLine/a:vat/a:vatID", "//a:vatCode/a:vatID"),
            ("//a:transaction/a:periodNumber", "//a:period/a:periodNumber"),
        ):
            self.assertLessEqual(
                set(self._texts(root, used)), set(self._texts(root, known)), used
            )

    def test_opening_balance_carries_the_result_of_earlier_years(self):
        self._invoice("2024-05-01", [1000])
        self._invoice("2025-05-01", [400], move_type="in_invoice")
        root = self._export()
        unaffected = self.company.get_unaffected_earnings_account().code
        line = root.xpath(f"//a:obLine[a:accID='{unaffected}']", namespaces=NS)
        self.assertEqual(len(line), 1)
        self.assertEqual(self._texts(line[0], "a:amnt|a:amntTp"), ["600.00", "C"])

    def test_opening_balance_in_the_middle_of_a_year(self):
        """Revenue since January is on its own account, not in the result"""
        self._invoice("2025-05-01", [1000])
        self._invoice("2026-02-01", [70])
        root = self._export(start="2026-04-01")
        revenue = self.company_data["default_account_revenue"].code
        line = root.xpath(f"//a:obLine[a:accID='{revenue}']", namespaces=NS)[0]
        self.assertEqual(self._texts(line, "a:amnt|a:amntTp"), ["70.00", "C"])
        self.assertEqual(self._texts(root, "//a:period/a:periodNumber")[0], "4")

    def test_storno(self):
        """A negative debit is a credit, or the file says the opposite of the books"""
        self.company.account_storno = True
        invoice = self._invoice("2026-02-01", [100])
        refund = invoice._reverse_moves(
            [{"invoice_date": date(2026, 2, 2), "date": date(2026, 2, 2)}]
        )
        refund.action_post()
        revenue = self.company_data["default_account_revenue"]
        item = refund.line_ids.filtered(lambda ln: ln.account_id == revenue)
        self.assertEqual((item.balance, item.credit), (100, -100))
        for version, namespace in (
            ("4.0", NAMESPACE),
            ("3.2", "http://www.auditfiles.nl/XAF/3.2"),
        ):
            record = self.env["xaf.auditfile.export"].create(
                {
                    "name": "A",
                    "date_start": "2026-01-01",
                    "date_end": "2026-12-31",
                    "version": version,
                }
            )
            record.button_generate()
            with ZipFile(BytesIO(record._get_auditfile_attachment().raw)) as files:
                root = etree.fromstring(files.read(files.namelist()[-1]))
            sides = [
                line.findtext(f"{{{namespace}}}amntTp")
                for line in root.iter(f"{{{namespace}}}trLine")
                if line.findtext(f"{{{namespace}}}accID") == revenue.code
            ]
            self.assertEqual(sorted(sides), ["C", "D"], version)
            # the totals are of the same amounts, not of the negative debits
            sums = {"D": Decimal(0), "C": Decimal(0)}
            for line in root.iter(f"{{{namespace}}}trLine"):
                amount = Decimal(line.findtext(f"{{{namespace}}}amnt"))
                self.assertGreaterEqual(amount, 0)
                sums[line.findtext(f"{{{namespace}}}amntTp")] += amount
            block = root.find(f".//{{{namespace}}}transactions")
            self.assertGreater(sums["D"], 200, version)
            self.assertEqual(
                [
                    Decimal(block.findtext(f"{{{namespace}}}total{side}"))
                    for side in ("Debit", "Credit")
                ],
                [sums["D"], sums["C"]],
                version,
            )

    def test_vat_on_the_items_adds_up_to_what_was_booked(self):
        invoice = self._invoice("2026-02-01", [0.33, 0.33, 0.33, 10.01, -2.22])
        booked = sum(invoice.line_ids.filtered("tax_line_id").mapped("balance"))
        root = self._export()
        amounts = root.xpath("//a:vat", namespaces=NS)
        self.assertEqual(len(amounts), 5)
        total = sum(
            Decimal(vat.findtext("a:vatAmnt", namespaces=NS))
            * (1 if vat.findtext("a:vatAmntTp", namespaces=NS) == "D" else -1)
            for vat in amounts
        )
        self.assertEqual(total, Decimal(f"{booked:.2f}"))
        self.assertEqual(set(self._texts(root, "//a:vat/a:vatPerc")), {"21.000"})

    def test_vat_without_a_base(self):
        """The bill of a carrier with only the VAT of an import on it"""
        tax = self.company_data["default_tax_purchase"]
        repartition = tax.invoice_repartition_line_ids.filtered("account_id")[:1]
        self._entry(
            "2026-02-01",
            (
                self.company_data["default_account_expense"],
                0.0,
                {"tax_ids": tax.ids},
            ),
            (
                repartition.account_id,
                55.55,
                {"tax_repartition_line_id": repartition.id},
            ),
            (self.company_data["default_account_payable"], -55.55, {}),
        )
        self.assertEqual(
            self._texts(self._export(), "//a:vat/a:vatAmnt|//a:vat/a:vatAmntTp"),
            ["55.55", "D"],
        )

    def test_the_number_of_the_vendor(self):
        bill = self._invoice("2026-02-01", [100], "in_invoice", ref="F-778")
        invoice = self._invoice("2026-02-01", [100], ref="PO-9")
        root = self._export()
        found = set(self._texts(root, "//a:trLine/a:invRef"))
        self.assertEqual(found, {"F-778", invoice.name})
        self.assertIn(bill.name, self._texts(root, "//a:trLine/a:docRef"))

    def test_an_account_that_left_the_company(self):
        """It has entries, so the file needs it on its list"""
        account = self.company_data["default_account_expense"].copy()
        self._entry(
            "2026-02-01",
            (account, 10, {}),
            (self.company_data["default_account_revenue"], -10, {}),
        )
        code = account.with_company(self.company).code
        self.env.flush_all()
        self.env.cr.execute(
            "DELETE FROM account_account_res_company_rel WHERE account_account_id = %s",
            [account.id],
        )
        self.env.invalidate_all()
        # the rules in _export: what an entry refers to is on the list
        self.assertIn(code, self._texts(self._export(), "//a:ledgerAccount/a:accID"))

    def test_note_on_a_file_from_before_the_upgrade(self):
        self._invoice("2025-02-01", [100])
        old, new, empty = self.env["xaf.auditfile.export"].create(
            [
                {
                    "name": name,
                    "version": version,
                    "date_start": "2025-01-01",
                    "date_end": "2025-12-31",
                }
                for name, version in (("Old", "3.2"), ("New", "4.0"), ("Empty", "3.2"))
            ]
        )
        (old | new).mapped(lambda item: item.button_generate())
        before = [len(item.message_ids) for item in (old, new, empty)]
        content = old.auditfile
        script = runpy.run_path(
            file_path(
                "l10n_nl_xaf_auditfile_export/migrations/19.0.1.3.0/post-migrate.py"
            )
        )
        script["migrate"](self.env.cr, "19.0.1.2.0")
        after = [len(item.message_ids) for item in (old, new, empty)]
        self.assertEqual(after, [before[0] + 1, before[1], before[2]])
        self.assertIn("This file is XAF 3.2.", old.message_ids[0].body)
        self.assertEqual(old.auditfile, content)

    def test_no_tax_id(self):
        record = self.env["xaf.auditfile.export"].create({"name": "A"})
        self.assertTrue(record.company_vat)
        self.company.vat = False
        self.assertFalse(record.company_vat)
        self._export()

    def test_reverse_charge_and_zero_rate_say_their_vat_code(self):
        reverse = self.env["account.tax"].search(
            [
                ("company_id", "=", self.company.id),
                ("type_tax_use", "=", "purchase"),
                ("invoice_repartition_line_ids.factor_percent", "=", -100),
                ("amount", "=", 21),
            ],
            limit=1,
        )
        zero = self.env["account.tax"].search(
            [
                ("company_id", "=", self.company.id),
                ("type_tax_use", "=", "sale"),
                ("amount", "=", 0),
                ("amount_type", "=", "percent"),
            ],
            limit=1,
        )
        self.assertTrue(reverse and zero)
        self._invoice("2026-02-01", [100], move_type="in_invoice", taxes=reverse)
        self._invoice("2026-02-01", [50], taxes=zero)
        root = self._export()
        vat = {
            node.findtext("a:vatID", namespaces=NS): node.findtext(
                "a:vatAmnt", namespaces=NS
            )
            for node in root.xpath("//a:vat", namespaces=NS)
        }
        self.assertEqual(vat, {str(reverse.id): "21.00", str(zero.id): "0.00"})
        code = root.xpath(f"//a:vatCode[a:vatID='{reverse.id}']", namespaces=NS)[0]
        accounts = self._texts(code, "a:vatToPayAccID|a:vatToClaimAccID")
        self.assertEqual(len(set(accounts)), 2)

    def test_fiscal_year_and_periods(self):
        self.company.write({"fiscalyear_last_month": "6", "fiscalyear_last_day": 30})
        self._invoice("2026-01-31", [10])
        root = self._export(start="2025-07-01", end="2026-06-30")
        self.assertEqual(self._texts(root, "//a:fiscalYear"), ["2025-2026"])
        self.assertEqual(
            self._texts(root, "//a:period/a:periodNumber"),
            [str(n) for n in range(1, 13)],
        )
        self.assertEqual(self._texts(root, "//a:transaction/a:periodNumber"), ["7"])

    def test_periods_of_an_odd_range(self):
        """From the 31st: each month is there once, and no day outside the range"""
        record = self.env["xaf.auditfile.export"].create(
            {"name": "A", "date_start": "2026-01-31", "date_end": "2026-04-15"}
        )
        self.assertEqual(
            [(p.date_start, p.date_end) for p in record.get_periods()],
            [
                (date(2026, 1, 31), date(2026, 1, 31)),
                (date(2026, 2, 1), date(2026, 2, 28)),
                (date(2026, 3, 1), date(2026, 3, 31)),
                (date(2026, 4, 1), date(2026, 4, 15)),
            ],
        )

    def test_a_contact_without_rank_is_on_the_list(self):
        """Sold to nobody yet, but there is an entry for them"""
        person = self.env["res.partner"].create({"name": "Employee"})
        expense = self.company_data["default_account_expense"]
        payable = self.company_data["default_account_payable"]
        self._entry(
            "2026-03-01",
            (expense, 50, {}),
            (payable, -50, {"partner_id": person.id}),
        )
        person.write({"customer_rank": 0, "supplier_rank": 0})
        self.env.flush_all()
        for version in ("4.0", "3.2"):
            record = self.env["xaf.auditfile.export"].create(
                {
                    "name": "A",
                    "date_start": "2026-01-01",
                    "date_end": "2026-12-31",
                    "version": version,
                }
            )
            self.assertIn(person, list(record.get_partners()))
        root = self._export()
        node = root.xpath(
            f"//a:customerSupplier[a:custSupID='{person.id}']", namespaces=NS
        )
        self.assertEqual(
            self._texts(node[0], "a:opBalDesc|a:clBalDesc|a:clBalTp"),
            ["0.00", "50.00", "C"],
        )

    def test_foreign_currency_and_odd_texts(self):
        self.partner_a.write(
            {
                "name": "<b>Müller & Zn</b> \U0001f600 مرحبا " + "x" * 500,
                "street": "Weg 1 " + "y" * 200,
                "zip": "1234 AB 567890",
                "country_id": self.env.ref("base.xi").id,
            }
        )
        self._invoice("2026-02-01", [100], currency_id=self.usd.id, ref="r" * 400)
        self._invoice(
            "2026-02-01", [100], "in_invoice", currency_id=self.usd.id, ref="q" * 400
        )
        root = self._export(name="?/:* " + "n" * 500)
        self.assertEqual(set(self._texts(root, "//a:currency/a:curCode")), {"USD"})
        self.assertNotIn("-", "".join(self._texts(root, "//a:curAmnt")))
        self.assertIn("GB", self._texts(root, "//a:customerSupplier//a:country"))

    def test_nothing_booked(self):
        root = self._export(start="2019-01-01", end="2019-12-31")
        self.assertEqual(self._texts(root, "//a:transactions/a:linesCount"), ["0"])
        self.assertEqual(self._texts(root, "//a:openingBalance/a:totalDebit"), ["0.00"])

    @mute_logger("odoo.addons.l10n_nl_xaf_auditfile_export.models.xaf_auditfile_export")
    def test_a_refused_file_says_why(self):
        self.company.country_id = False
        record = self.env["xaf.auditfile.export"].create({"name": "A"})
        record.button_generate()
        self.assertFalse(record.auditfile_success)
        body = record.message_ids[:1].body
        self.assertIn("taxRegistrationCountry", body)
        self.assertIn("The file does not follow the standard", body)
        for noise in ("xmllint", "non-zero exit", "{http", ".xaf", "/tmp"):
            self.assertNotIn(noise, body)

    def test_random_books(self):
        """Two hundred random entries over three years: the file is the ledger"""
        rng = random.Random(2026)
        accounts = [
            self.company_data[f"default_account_{kind}"]
            for kind in ("revenue", "expense", "receivable", "payable", "assets")
        ]
        accounts += self.company_data["default_journal_bank"].default_account_id
        for _n in range(150):
            day = date(rng.randint(2024, 2026), rng.randint(1, 12), rng.randint(1, 28))
            amount = round(rng.uniform(-5000, 5000), 2)
            part = round(amount * rng.random(), 2)
            one, two, three = rng.sample(accounts, 3)
            partner = rng.choice((self.partner_a, self.partner_b))
            self._entry(
                day,
                (one, amount, {"partner_id": partner.id}),
                (two, -part, {"partner_id": partner.id}),
                (three, round(part - amount, 2), {"partner_id": partner.id}),
            )
        for _n in range(50):
            day = date(rng.randint(2024, 2026), rng.randint(1, 12), rng.randint(1, 28))
            self._invoice(
                day,
                [
                    round(rng.uniform(-100, 900), 2) + 200
                    for _i in range(rng.randint(1, 4))
                ],
                rng.choice(("out_invoice", "in_invoice", "out_refund", "in_refund")),
                currency_id=rng.choice((self.company.currency_id, self.usd)).id,
            )
        root = self._export()
        closing = {}
        for path in ("//a:obLine", "//a:trLine"):
            for line in root.xpath(path, namespaces=NS):
                sign = 1 if line.findtext("a:amntTp", namespaces=NS) == "D" else -1
                code = line.findtext("a:accID", namespaces=NS)
                closing[code] = closing.get(code, Decimal(0)) + sign * Decimal(
                    line.findtext("a:amnt", namespaces=NS)
                )
        ledger = {}
        result = Decimal(0)
        for account, balance in self.env["account.move.line"]._read_group(
            [
                ("company_id", "=", self.company.id),
                ("parent_state", "=", "posted"),
                ("date", "<=", "2026-12-31"),
            ],
            ["account_id"],
            ["balance:sum"],
        ):
            old = Decimal(0)
            if account.internal_group in ("income", "expense"):
                old = sum(
                    Decimal(f"{line.balance:.2f}")
                    for line in self.env["account.move.line"].search(
                        [
                            ("account_id", "=", account.id),
                            ("parent_state", "=", "posted"),
                            ("date", "<", "2026-01-01"),
                        ]
                    )
                )
            result += old
            ledger[account.code] = Decimal(f"{balance:.2f}") - old
        unaffected = self.company.get_unaffected_earnings_account().code
        ledger[unaffected] = ledger.get(unaffected, Decimal(0)) + result
        self.assertEqual(
            {k: v for k, v in closing.items() if v},
            {k: v for k, v in ledger.items() if v},
        )
        # what the customers and vendors have open is the ledger's too
        partners = root.xpath("//a:customerSupplier", namespaces=NS)
        open_at_end = sum(
            Decimal(p.findtext("a:clBalDesc", namespaces=NS))
            * (1 if p.findtext("a:clBalTp", namespaces=NS) == "D" else -1)
            for p in partners
        )
        self.assertEqual(
            open_at_end,
            sum(
                ledger[self.company_data[f"default_account_{kind}"].code]
                for kind in ("receivable", "payable")
            ),
        )
