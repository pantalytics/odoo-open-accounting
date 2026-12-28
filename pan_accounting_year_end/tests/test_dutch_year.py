# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from datetime import date

from freezegun import freeze_time

from odoo import Command
from odoo.tests import Form, new_test_user, tagged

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

    def file(self, start, end, post=True, final=True):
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
        if post and final:
            statement.finalize()
        return statement

    def test_posted_is_not_filed(self):
        """Only the last step says it was sent. Of a year ago, posted is enough."""
        self.book("2024-08-10", 100, self.eu, self.german)
        self.book("2024-11-10", 100, self.high)
        self.file("2024-07-01", "2024-09-30", final=False)
        self.file("2024-10-01", "2024-12-31", final=False)
        quarter = self.file("2025-01-01", "2025-03-31", final=False)

        def due():
            return {
                (row["name"], row["date_to"]): row["state"]
                for row in self.env.company._pan_returns(
                    date(2024, 7, 1), date(2025, 3, 31)
                )
            }

        first = {
            ("VAT Return", date(2024, 9, 30)): "done",
            ("ICP", date(2024, 9, 30)): "done",
            ("VAT Return", date(2024, 12, 31)): "done",
        }
        last = ("VAT Return", date(2025, 3, 31))
        self.assertEqual(due(), {**first, last: "open"})
        row = (
            self.env["pan.return.due"]
            ._pan_fill()
            .filtered(lambda row: row.date_to == date(2025, 3, 31))
        )
        self.assertEqual((row.state, row.res_id), ("late", quarter.id))
        self.assertEqual(self.checked(self.env.company, last[1], "returns")[1], 1)
        quarter.finalize()
        self.assertEqual(due(), {**first, last: "done"})
        self.assertEqual(
            self.checked(self.env.company, last[1], "returns"), ("passed", 0)
        )
        # On the day a year after it was due it still counts, the day after not
        with freeze_time("2026-04-30"):
            self.env.cr.execute(
                "UPDATE l10n_nl_vat_statement SET state = 'posted' WHERE id = %s",
                [quarter.id],
            )
            self.env.invalidate_all()
            self.assertEqual(due()[last], "open")
        with freeze_time("2026-05-01"):
            self.assertEqual(due()[last], "done")

    def test_reader_clicks_a_return(self):
        """Read-only opens the return that is there, and makes none"""
        self.book("2025-05-10", 100, self.high)
        self.file("2025-04-01", "2025-06-30", final=False)
        reader = new_test_user(
            self.env,
            "due_reader",
            "base.group_user,account.group_account_readonly",
            company_id=self.env.company.id,
            company_ids=[Command.set(self.env.company.ids)],
        )
        rows = self.env["pan.return.due"].with_user(reader)._pan_fill().sudo(False)
        self.assertTrue(rows.filtered("res_id"))
        self.assertTrue(rows.filtered(lambda row: not row.res_id))
        for row in rows:
            action = row.action_open()
            there = row.res_model if row.res_id else "pan.return.due"
            self.assertEqual(action["res_model"], there)
            record = self.env[action["res_model"]].with_user(reader)
            self.assertTrue(record.browse(action["res_id"]).read(["name", "state"]))

    def test_title_of_a_return_from_the_list(self):
        self.book("2025-05-10", 100, self.high)
        row = (
            self.env["pan.return.due"]
            ._pan_fill()
            .filtered(lambda row: row.date_to == date(2025, 6, 30))
        )
        form = Form(
            self.env["l10n.nl.vat.statement"].with_context(
                **row.action_open()["context"]
            )
        )
        self.assertIn("2025-04-01 2025-06-30", form.name)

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
        self.file("2025-01-01", "2025-01-31", final=False)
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

    # --- Branches, a VAT group and the small businesses scheme -------------------------

    def company_with(self, name, **vals):
        company = self.env["res.company"].create(
            {"name": name, "country_id": self.env.ref("base.nl").id, **vals}
        )
        self.env.user.company_ids += company
        self.cr.precommit.run()
        if not company.parent_id:
            self.env["account.chart.template"].try_loading(
                "nl", company, install_demo=False
            )
        return company

    def sell(self, company, day, amount, partner=None, tax="btw_21"):
        """On an own account per company: a fiscal year of numbers known by hand"""
        chart = self.env["account.chart.template"].with_company(company)
        move = (
            self.env["account.move"]
            .with_company(company)
            .create(
                {
                    "move_type": "out_invoice",
                    "company_id": company.id,
                    "partner_id": (partner or self.partner_a).id,
                    "invoice_date": day,
                    "date": day,
                    "invoice_line_ids": [
                        Command.create(
                            {
                                "name": "Line",
                                "price_unit": amount,
                                "tax_ids": [Command.set(chart.ref(tax).ids)],
                            }
                        )
                    ],
                }
            )
        )
        move.action_post()
        return move

    def checked(self, company, day, code, kind="quarter"):
        self.env.flush_all()
        self.env.invalidate_all()
        Closing = self.env["pan.closing"]
        closing = Closing.search(
            [
                ("company_id", "=", company.id),
                ("kind", "=", kind),
                ("date_to", "=", day),
            ]
        ) or Closing.create({"kind": kind, "day": day, "company_id": company.id})
        closing.action_refresh()
        check = closing.check_ids.filtered(lambda check: check.code == code)
        return (check.status, check.item_count)

    def need(self, model="res.company", name="_pan_btw_companies"):
        if not hasattr(self.env[model], name):
            self.skipTest("Needs another Dutch module")

    def test_a_branch_on_no_return(self):
        """The return of the company was posted without its branch"""
        self.need()
        main = self.env.company
        main.vat = "NL000099998B57"
        branch = self.company_with("Branch", parent_id=main.id)
        below = self.company_with("Below", parent_id=branch.id)
        self.sell(main, "2025-02-10", 1000)
        statement = self.file("2025-01-01", "2025-03-31", post=False)
        self.env.cr.execute("DELETE FROM pan_l10n_nl_vat_statement_branch_rel")
        statement.write(
            {
                "multicompany_fiscal_unit": False,
                "fiscal_unit_company_ids": [Command.clear()],
            }
        )
        statement.post()
        day = "2025-03-31"
        self.assertEqual(self.checked(main, day, "left_out"), ("passed", 0))
        self.sell(branch, "2025-02-11", 5000)
        self.sell(below, "2025-02-12", 200)
        self.assertEqual(self.checked(main, day, "left_out"), ("todo", 2))
        statement.reset()
        statement.statement_update()
        self.assertEqual(self.checked(main, day, "returns"), ("todo", 1))
        statement.post()
        self.assertEqual(self.checked(main, day, "returns"), ("todo", 1))
        statement.finalize()
        self.assertEqual(self.checked(main, day, "returns"), ("passed", 0))
        self.assertEqual(self.checked(main, day, "left_out"), ("passed", 0))
        self.assertEqual(statement.btw_total, 1302)

    def test_what_a_branch_files(self):
        self.need()
        main = self.env.company
        main.vat = "NL000099998B57"
        branch = self.company_with("Branch", parent_id=main.id)
        own = self.company_with("Own", parent_id=main.id, vat="NL123456782B90")

        def due(company):
            rows = company._pan_returns(date(2025, 1, 1), date(2025, 12, 31))
            return [(row["name"], row["date_to"].month, row["state"]) for row in rows]

        # Only the branch sells: the company above it files
        self.sell(branch, "2025-08-10", 100, self.german, "btw_X0_producten")
        self.assertEqual(
            due(main),
            [("VAT Return", 9, "open"), ("ICP", 9, "open"), ("VAT Return", 12, "open")],
        )
        self.assertEqual(due(branch), [])
        self.assertEqual(due(own), [])
        self.sell(own, "2025-11-10", 100)
        self.assertEqual(due(own), [("VAT Return", 12, "open")])
        self.file("2025-07-01", "2025-09-30")
        self.assertEqual(due(main)[0], ("VAT Return", 9, "done"))
        self.assertEqual(due(branch), [])
        # Once in the list: of the company, not of the branch too
        self.assertEqual(self.checked(main, "2025-12-31", "returns"), ("todo", 2))

    def test_small_businesses_scheme(self):
        self.need(name="_pan_kor_on")
        company = self.env.company
        company.write({"pan_kor_start": "2025-04-01", "pan_kor_end": "2025-11-15"})
        self.sell(company, "2025-02-10", 1000)
        self.file("2025-01-01", "2025-03-31")
        self.sell(company, "2025-05-10", 1000, tax="pan_kor_verkoop")

        def due():
            rows = company._pan_returns(date(2025, 1, 1), date(2025, 12, 31))
            return [(row["date_to"].month, row["state"]) for row in rows]

        # The last quarter is partly outside the scheme
        self.assertEqual(due(), [(3, "done"), (12, "open")])
        self.assertEqual(self.checked(company, "2025-06-30", "returns"), ("passed", 0))
        # VAT that was reverse-charged is filed all the same
        bill = self.env["account.move"].create(
            {
                "move_type": "in_invoice",
                "partner_id": self.german.id,
                "invoice_date": "2025-08-10",
                "date": "2025-08-10",
                "invoice_line_ids": [
                    Command.create(
                        {
                            "name": "Goods",
                            "price_unit": 300,
                            "tax_ids": [
                                Command.set(
                                    self.env["account.chart.template"]
                                    .ref("btw_I_21")
                                    .ids
                                )
                            ],
                        }
                    )
                ],
            }
        )
        bill.action_post()
        self.assertEqual(due(), [(3, "done"), (9, "open"), (12, "open")])
        self.assertEqual(self.checked(company, "2025-09-30", "returns"), ("todo", 1))
        day = "2025-09-01"
        bill._reverse_moves([{"date": day, "invoice_date": day}], cancel=True)
        self.assertEqual(due(), [(3, "done"), (12, "open")])
        # Somebody makes a return: then it is there
        self.file("2025-04-01", "2025-06-30", post=False)
        self.assertEqual(due(), [(3, "done"), (6, "open"), (12, "open")])

    def sheet(self, *companies):
        """{rubriek: cells}, [(what, reason)]"""
        self.env.flush_all()
        self.env.invalidate_all()
        report = self.env["pan.year.report"].create(
            {
                "report": "vat",
                "date_to": "2025-12-31",
                "company_ids": [Command.set([company.id for company in companies])],
            }
        )
        blocks = report._pan_sheets()[0]["blocks"][3:]
        rows = {
            row[1][0]: [round(value, 2) for value in row[1][1:]]
            for row in blocks[0]["rows"]
        }
        named = (
            [(row[1][1], row[1][3]) for row in blocks[1]["rows"]] if blocks[1:] else []
        )
        return rows, named

    def test_a_shared_return(self):
        """Two companies on one return: the file of each has its own part of it"""
        main = self.env.company
        main.vat = "NL000099998B57"
        if "pan.l10n.nl.vat.group" in self.env:
            other = self.company_with("Sister", vat="NL123456782B90")
            self.env["pan.l10n.nl.vat.group"].create(
                {
                    "name": "Group",
                    "company_id": main.id,
                    "member_ids": [
                        Command.create(
                            {"company_id": other.id, "date_from": "2024-01-01"}
                        )
                    ],
                }
            )
        else:
            self.need()
            other = self.company_with("Branch", parent_id=main.id)
        self.sell(main, "2025-02-10", 1000)
        self.sell(other, "2025-02-11", 300)
        self.sell(other, "2025-02-12", 100, tax="btw_9")
        statement = self.file("2025-01-01", "2025-03-31", post=False)
        statement.post()
        # A return from before the check on this, with something filled in by hand: that is
        # of the company that files
        line = statement.line_ids.filtered(lambda line: line.code == "1d")
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE l10n_nl_vat_statement_line SET btw = 7 WHERE id = %s", [line.id]
        )
        late = self.sell(other, "2025-05-01", 60)
        rows, named = self.sheet(main)
        self.assertEqual(
            rows,
            {
                "1a turnover": [1000, 1000, 0, 0, 0, 0],
                "1a VAT": [210, 210, 0, 0, 0, 0],
                "1d VAT": [0, 7, -7, 0, 0, -7],
            },
        )
        self.assertEqual(named, [])
        rows, named = self.sheet(other)
        self.assertEqual(
            rows,
            {
                "1a turnover": [360, 300, 60, 60, 0, 0],
                "1a VAT": [75.6, 63, 12.6, 12.6, 0, 0],
                "1b turnover": [100, 100, 0, 0, 0, 0],
                "1b VAT": [9, 9, 0, 0, 0, 0],
            },
        )
        self.assertEqual(
            named,
            [
                (statement.name, f"On the return of {main.name}"),
                (late.name, "On no return"),
            ],
        )
        rows, named = self.sheet(main, other)
        self.assertEqual(rows["1a VAT"], [285.6, 273, 12.6, 12.6, 0, 0])
        self.assertEqual(named, [(late.name, "On no return")])
