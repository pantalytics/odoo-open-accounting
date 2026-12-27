# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from datetime import date

from freezegun import freeze_time

from odoo import Command
from odoo.tests import tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


@tagged("post_install", "post_install_l10n", "-at_install")
class TestDutchYear(AccountTestInvoicingCommon):
    @classmethod
    @AccountTestInvoicingCommon.setup_country("nl")
    def setUpClass(cls):
        super().setUpClass()
        clock = freeze_time("2026-02-10")
        clock.start()
        cls.addClassCleanup(clock.stop)
        cls.dutch = "l10n.nl.vat.statement" in cls.env
        template = cls.env["account.chart.template"].with_company(cls.env.company)
        cls.high, cls.low, cls.eu = (
            template.ref(key) for key in ("btw_21", "btw_9", "btw_X0_producten")
        )
        cls.german = cls.env["res.partner"].create(
            {
                "name": "Beispiel GmbH",
                "country_id": cls.env.ref("base.de").id,
                "vat": "DE123456788",
                "is_company": True,
            }
        )

    def setUp(self):
        super().setUp()
        if not self.dutch:
            self.skipTest("Without the Dutch VAT return")

    def book(self, day, amount, tax=None, partner=None, kind="out_invoice"):
        move = self.env["account.move"].create(
            {
                "move_type": kind,
                "partner_id": (partner or self.partner_a).id,
                "invoice_date": day,
                "date": day,
                "invoice_line_ids": [
                    Command.create(
                        {
                            "name": "Line",
                            "price_unit": amount,
                            "account_id": self.company_data[
                                "default_account_revenue"
                            ].id,
                            "tax_ids": [Command.set(tax.ids if tax else [])],
                        }
                    )
                ],
            }
        )
        move.action_post()
        return move

    def file(self, start, end, post=True):
        statement = self.env["l10n.nl.vat.statement"].create(
            {
                "name": f"{start}",
                "company_id": self.env.company.id,
                "from_date": start,
                "to_date": end,
            }
        )
        statement.statement_update()
        if post:
            statement.post()
        return statement

    def test_what_is_due(self):
        self.book("2025-05-10", 100, self.high)
        self.book("2025-08-10", 100, self.eu, self.german)
        rows = {
            (row["name"], row["date_to"]): (row["state"], row["date_due"])
            for row in self.env.company._pan_returns(
                date(2025, 1, 1), date(2025, 12, 31)
            )
        }
        self.assertEqual(
            rows,
            {
                ("VAT Return", date(2025, 6, 30)): ("open", date(2025, 7, 31)),
                ("VAT Return", date(2025, 9, 30)): ("open", date(2025, 10, 31)),
                ("ICP", date(2025, 9, 30)): ("open", date(2025, 10, 31)),
                ("VAT Return", date(2025, 12, 31)): ("open", date(2026, 1, 31)),
            },
        )
        closing = self.env["pan.closing"].create({"kind": "year", "day": "2025-12-31"})
        check = closing.check_ids.filtered(lambda check: check.code == "returns")
        self.assertEqual((check.status, check.item_count), ("todo", 4))
        self.file("2025-04-01", "2025-06-30")
        self.file("2025-07-01", "2025-09-30")
        check.invalidate_recordset()
        self.assertEqual(check.item_count, 1)
        self.file("2025-10-01", "2025-12-31")
        check.invalidate_recordset()
        self.assertEqual(check.status, "passed")
        due = self.env["pan.return.due"]._pan_fill()
        coming = due.filtered(lambda row: row.state == "coming")
        self.assertEqual(coming.mapped("date_to"), [date(2026, 3, 31)])
        self.assertEqual(coming.date_due, date(2026, 4, 30))
        self.assertEqual(coming.action_open()["res_model"], "l10n.nl.vat.statement")

    def test_monthly_and_yearly(self):
        self.book("2025-01-10", 100, self.high)
        self.file("2025-01-01", "2025-01-31")
        company = self.env.company
        rows = company._pan_returns(date(2025, 1, 1), date(2025, 12, 31))
        self.assertEqual(len(rows), 12)
        self.assertEqual(rows[1]["date_due"], date(2025, 3, 31))
        for statement in self.env["l10n.nl.vat.statement"].search(
            [], order="to_date desc"
        ):
            statement.reset()
        self.env["l10n.nl.vat.statement"].search([]).unlink()
        self.file("2025-01-01", "2025-12-31")
        [row] = company._pan_returns(date(2025, 1, 1), date(2025, 12, 31))
        self.assertEqual((row["state"], row["date_due"]), ("done", date(2026, 3, 31)))

    def test_turnover_against_the_returns(self):
        self.book("2025-02-10", 1000, self.high)
        self.book("2025-03-10", 100, self.high, kind="out_refund")
        self.book("2025-02-15", 300, self.low)
        self.book("2025-02-20", 500, self.eu, self.german)
        self.book("2025-02-25", 40)
        self.file("2025-01-01", "2025-03-31")
        # After the return was posted
        late = self.book("2025-03-20", 60, self.high)
        report = self.env["pan.year.report"].create(
            {"report": "vat", "date_to": "2025-12-31"}
        )
        [sheet] = report._pan_sheets()
        accounts, taxes, bridge, rubrieken, entries = sheet["blocks"]
        self.assertEqual(accounts["rows"][-1][1][-1], 1800)
        self.env.cr.execute(
            """SELECT -SUM(l.balance) FROM account_move_line l
                 JOIN account_account a ON a.id = l.account_id
                WHERE l.company_id = %s AND l.parent_state = 'posted'
                  AND a.account_type LIKE 'income%%'""",
            [self.env.company.id],
        )
        self.assertEqual(float(self.env.cr.fetchone()[0]), 1800)
        per_tax = {row[1][0]: row[1][1:] for row in taxes["rows"]}
        self.assertEqual(per_tax["Total"], [1760, 0, round(960 * 0.21 + 27, 2)])
        self.assertEqual(bridge["rows"][0][1][1], 1800)
        self.assertEqual(bridge["rows"][-1][1][1], 1760)
        self.assertEqual([row[1][1] for row in bridge["rows"][1:-1]], [-40])
        rows = {
            row[1][0]: [round(value, 2) for value in row[1][1:]]
            for row in rubrieken["rows"]
        }
        self.assertEqual(rows["1a turnover"], [960, 900, 60, 60, 0, 0])
        self.assertEqual(rows["1a VAT"], [201.6, 189, 12.6, 12.6, 0, 0])
        self.assertEqual(rows["1b turnover"], [300, 300, 0, 0, 0, 0])
        self.assertEqual(rows["3b turnover"], [500, 500, 0, 0, 0, 0])
        self.assertEqual([row[1][1] for row in entries["rows"]], [late.name])
        closing = self.env["pan.closing"].create({"kind": "year", "day": "2025-12-31"})
        check = closing.check_ids.filtered(lambda check: check.code == "left_out")
        self.assertEqual((check.status, check.item_count), ("todo", 1))
