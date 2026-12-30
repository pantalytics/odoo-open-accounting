# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""Compare with Odoo: our VAT return next to Odoo's own Dutch tax report,
for a period with every kind of entry a Dutch SME books, and proof that the
comparison writes no journal entry."""

import ast
from datetime import date
from pathlib import Path
from unittest.mock import patch

from odoo import Command
from odoo.tests import tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

from ..models import odoo_tax_report


@tagged("post_install", "-at_install")
class TestCompareWithOdoo(AccountTestInvoicingCommon):
    @classmethod
    @AccountTestInvoicingCommon.setup_country("nl")
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.company.write({"vat": "NL000099998B57"})
        tmpl = cls.env["account.chart.template"].with_company(cls.company)
        cls.tax = {
            key: tmpl.ref(key)
            for key in (
                "btw_21",
                "btw_9",
                "btw_X0_producten",
                "btw_X0_diensten",
                "btw_ink_0",
                "btw_E2",
            )
        }
        Partner = cls.env["res.partner"]

        def partner(name, country, vat=False):
            return Partner.create(
                {
                    "name": name,
                    "country_id": cls.env.ref(f"base.{country}").id,
                    "vat": vat,
                    "is_company": True,
                }
            )

        cls.customer_nl = partner("Bakkerij Jansen", "nl")
        cls.customer_de = partner("Müller GmbH", "de", "DE123456788")
        cls.customer_be = partner("Dupont SA", "be", "BE0477472701")
        cls.subcontractor_nl = partner("Bouwbedrijf De Vries", "nl")
        cls.vendor_us = partner("Acme Inc.", "us")
        cls.env["l10n.nl.vat.statement"].search([]).unlink()

    def _book(self, move_type, partner, amount, tax):
        day = date(2026, 2, 10)
        move = self.env["account.move"].create(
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

    def _book_period(self):
        tax = self.tax
        self._book("out_invoice", self.customer_nl, 1000.00, tax["btw_21"])
        self._book("out_invoice", self.customer_nl, 200.00, tax["btw_9"])
        self._book("out_refund", self.customer_nl, 100.00, tax["btw_21"])
        self._book("out_invoice", self.customer_de, 500.00, tax["btw_X0_producten"])
        self._book("out_invoice", self.customer_be, 300.00, tax["btw_X0_diensten"])
        # Reverse charge (verlegd): 2a and 5b.
        self._book("in_invoice", self.subcontractor_nl, 1000.00, tax["btw_ink_0"])
        # Import of goods from outside the EU: 4a and 5b.
        self._book("in_invoice", self.vendor_us, 400.00, tax["btw_E2"])

    def _tax_on_tag(self, tag_name):
        """A purchase tax whose VAT lands on one rubriek of section 5."""
        tag = self.env["account.account.tag"]._get_tax_tags(
            tag_name, self.env.ref("base.nl").id
        )
        self.assertTrue(tag, tag_name)

        def repartition():
            return [
                Command.create({"repartition_type": "base"}),
                Command.create(
                    {"repartition_type": "tax", "tag_ids": [Command.set(tag.ids)]}
                ),
            ]

        return self.env["account.tax"].create(
            {
                "name": f"Test {tag_name}",
                "amount": 10,
                "type_tax_use": "purchase",
                "invoice_repartition_line_ids": repartition(),
                "refund_repartition_line_ids": repartition(),
            }
        )

    def _compare(self):
        statement = self.env["l10n.nl.vat.statement"].create(
            {"from_date": date(2026, 1, 1), "to_date": date(2026, 3, 31)}
        )
        statement.statement_update()
        statement.pan_compare_update()
        rows = {
            (ln.code, ln.column): (round(ln.amount_ours, 2), round(ln.amount_odoo, 2))
            for ln in statement.pan_compare_line_ids
        }
        return statement, rows

    def test_equal_where_both_agree(self):
        self._book_period()
        statement, rows = self._compare()
        expected = {
            ("1a", "omzet"): 900.00,
            ("1a", "btw"): 189.00,
            ("1b", "omzet"): 200.00,
            ("1b", "btw"): 18.00,
            ("2a", "omzet"): 1000.00,
            ("2a", "btw"): 210.00,
            ("3b", "omzet"): 800.00,
            ("4a", "omzet"): 400.00,
            ("4a", "btw"): 84.00,
            ("5a", "btw"): 501.00,
            ("5b", "btw"): 294.00,
            ("5c", "btw"): 207.00,
            ("5g", "btw"): 207.00,
        }
        for key, (ours, odoo) in rows.items():
            self.assertEqual(ours, odoo, key)
            self.assertEqual(ours, expected.get(key, 0.0), key)
        self.assertEqual(statement.pan_compare_source, odoo_tax_report.COMMUNITY)
        self.assertTrue(statement.pan_compare_equal)
        self.assertEqual(statement.pan_compare_verdict, "All rubrieken equal.")
        # The known difference is named even when the amounts agree.
        line_5g = statement.pan_compare_line_ids.filtered(lambda ln: ln.code == "5g")
        self.assertIn("5c - 5d - 5e - 5f", line_5g.note)

    def test_5g_differs(self):
        """OCA's 5g is 5c + 5d, Odoo's 5c - 5d - 5e - 5f (README, open
        fiscal question 2). With an amount in 5d and in 5e the compare shows
        where they part."""
        self._book_period()
        self._book(
            "in_invoice", self.subcontractor_nl, 100.00, self._tax_on_tag("5d (BTW)")
        )
        self._book(
            "in_invoice", self.subcontractor_nl, 200.00, self._tax_on_tag("5e (BTW)")
        )
        statement, rows = self._compare()
        # Odoo: +balance of the 10.00 and 20.00 debit; OCA: -balance.
        self.assertEqual(rows[("5d", "btw")], (-10.00, 10.00))
        self.assertEqual(rows[("5e", "btw")], (-20.00, 20.00))
        # OCA 207 + (-10); Odoo 207 - 10 - 20.
        self.assertEqual(rows[("5g", "btw")], (197.00, 177.00))
        for key in set(rows) - {("5d", "btw"), ("5e", "btw"), ("5g", "btw")}:
            self.assertEqual(rows[key][0], rows[key][1], key)
        self.assertFalse(statement.pan_compare_equal)
        self.assertEqual(
            statement.pan_compare_verdict, "3 rubrieken differ: 5d, 5e, 5g."
        )
        line_5g = statement.pan_compare_line_ids.filtered(lambda ln: ln.code == "5g")
        self.assertTrue(line_5g.differs)
        self.assertEqual(line_5g.difference, 20.00)

    def _journal_snapshot(self):
        self.env.flush_all()
        snapshot = {}
        for table in ("account_move", "account_move_line"):
            self.env.cr.execute(f"SELECT * FROM {table} ORDER BY id")
            snapshot[table] = self.env.cr.fetchall()
        self.env.cr.execute(
            "SELECT account_move_line_id, account_account_tag_id"
            " FROM account_account_tag_account_move_line_rel ORDER BY 1, 2"
        )
        snapshot["tags"] = self.env.cr.fetchall()
        return snapshot

    def test_compare_writes_no_journal_entry(self):
        self._book_period()
        before = self._journal_snapshot()
        self.assertTrue(before["account_move_line"])
        statement, _rows = self._compare()
        statement.pan_compare_update()
        self.assertEqual(self._journal_snapshot(), before)

    def test_install_adds_no_journal_entry(self):
        """The module ships no entries. Its install hook corrects taxes, and says that
        it leaves the entries: test_tax_rules, test_books_with_entries."""
        shipped = self.env["ir.model.data"].search(
            [
                ("module", "=", "pan_l10n_nl_books"),
                ("model", "in", ("account.move", "account.move.line")),
            ]
        )
        self.assertFalse(shipped)
        manifest = ast.literal_eval(
            (Path(__file__).parent.parent / "__manifest__.py").read_text()
        )
        for hook in ("pre_init_hook", "uninstall_hook"):
            self.assertNotIn(hook, manifest)
        shipped = ("security/", "views/", "wizards/", "report/")
        self.assertFalse([f for f in manifest["data"] if not f.startswith(shipped)])

    def test_enterprise_engine_when_installed(self):
        """With account_reports installed its engine gives Odoo's numbers.
        Enterprise is not here, so a stand-in answers with Community's."""
        self._book_period()
        report = self.env.ref(odoo_tax_report.REPORT_XMLID)
        community = odoo_tax_report._community_amounts(
            self.env,
            report.sudo(),
            self.company.ids,
            date(2026, 1, 1),
            date(2026, 3, 31),
        )
        expressions = report.line_ids.expression_ids

        def fake_compute(_report, exprs, options):
            self.assertEqual(options["date"]["date_to"], "2026-03-31")
            return {
                "column": {
                    expr: {"value": community[(expr.report_line_id.code, expr.label)]}
                    for expr in exprs
                }
            }

        Report = type(self.env["account.report"])
        with (
            patch.object(odoo_tax_report, "enterprise_installed", return_value=True),
            patch.object(Report, "get_options", lambda _r, prev: prev, create=True),
            patch.object(
                Report,
                "_compute_expression_totals_for_each_column_group",
                fake_compute,
                create=True,
            ),
        ):
            statement, rows = self._compare()
        self.assertEqual(len(expressions), len(community))
        self.assertEqual(statement.pan_compare_source, odoo_tax_report.ENTERPRISE)
        self.assertTrue(statement.pan_compare_equal, statement.pan_compare_verdict)
