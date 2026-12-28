# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""Book a quarter of sample invoices on Odoo's real Dutch chart of accounts
and check what lands on the VAT return, the ICP declaration and the XAF
audit file."""

import base64
import io
import runpy
import zipfile
from datetime import date

import openpyxl
from dateutil.relativedelta import relativedelta
from freezegun import freeze_time
from lxml import etree

from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, new_test_user, tagged
from odoo.tools import file_path
from odoo.tools.convert import convert_file
from odoo.tools.misc import formatLang
from odoo.tools.translate import code_translations

from ..models import filing
from .common import DutchBooksCommon


@tagged("post_install", "-at_install")
class TestDutchBooks(DutchBooksCommon):
    def test_vat_return_totals(self):
        self._book_quarter()
        statement = self._statement()
        lines = {ln.code: ln for ln in statement.line_ids}

        def amounts(code):
            return round(lines[code].omzet, 2), round(lines[code].btw, 2)

        # 1000.10 - 100.00 at 21%: 210.02 - 21.00 VAT
        self.assertEqual(amounts("1a"), (900.10, 189.02))
        self.assertEqual(amounts("1b"), (200.00, 18.00))
        self.assertEqual(round(lines["3b"].omzet, 2), 1050.00)
        # Intra-EU purchase: VAT owed at 4b and deducted at 5b.
        self.assertEqual(amounts("4b"), (1000.00, 210.00))
        self.assertEqual(round(lines["5a"].btw, 2), 417.02)
        # 84.12 on the Dutch bill + 210.00 on the intra-EU purchase
        self.assertEqual(round(lines["5b"].btw, 2), 294.12)
        self.assertEqual(round(lines["5c"].btw, 2), 122.90)

        # Whole euros, in the entrepreneur's favour.
        self.assertEqual(lines["1a"].pan_filing_omzet, 900)
        self.assertEqual(lines["1a"].pan_filing_btw, 189)
        self.assertEqual(lines["5a"].pan_filing_btw, 417)
        self.assertEqual(lines["5b"].pan_filing_btw, 295)
        self.assertEqual(lines["5c"].pan_filing_btw, 122)
        self.assertEqual(statement.pan_filing_total, 122)

    def test_icp_declaration(self):
        self._book_quarter()
        statement = self._statement()
        icp = {ln.partner_id: ln for ln in statement.pan_icp_line_ids}
        self.assertEqual(set(icp), {self.customer_de, self.customer_be})
        self.assertEqual(icp[self.customer_de].amount_goods, 750.00)
        self.assertEqual(icp[self.customer_de].amount_services, 0.0)
        self.assertEqual(icp[self.customer_de].vat, "DE123456788")
        self.assertEqual(icp[self.customer_be].amount_services, 300.00)
        self.assertEqual(statement.pan_icp_total, 1050.00)
        self.assertEqual(statement.pan_icp_deadline, date(2026, 4, 30))
        self.assertTrue(statement.pan_ready, statement.pan_check_messages)

        # Posting keeps the ICP; reset to draft rebuilds it.
        statement.post()
        self.assertEqual(statement.pan_icp_total, 1050.00)
        statement.reset()
        self.assertEqual(statement.pan_icp_total, 1050.00)
        statement.statement_update()
        self.assertEqual(
            round(statement.line_ids.filtered(lambda ln: ln.code == "3b").omzet, 2),
            1050.00,
        )

    def test_checks_before_filing(self):
        no_vat = self.env["res.partner"].create(
            {
                "name": "Sans Numéro SARL",
                "country_id": self.env.ref("base.fr").id,
                "vat": "FR23334175221",
            }
        )
        self._book("out_invoice", no_vat, 80.00, self.tax["btw_X0_producten"])
        no_vat.vat = False
        untagged_tax = self.env["account.tax"].create(
            {"name": "Home-made 21%", "amount": 21, "type_tax_use": "sale"}
        )
        self._book("out_invoice", self.customer_nl, 100.00, untagged_tax)
        statement = self._statement()
        self.assertFalse(statement.pan_ready)
        self.assertIn(
            "Sans Numéro SARL has no VAT number", statement.pan_check_messages
        )
        self.assertIn(
            "VAT without a Dutch rubriek, so not on this return: INV/",
            statement.pan_check_messages,
        )
        self.assertIn("(21.00).", statement.pan_check_messages)

    def test_a_tax_grid_without_a_tax(self):
        """Private use at 1d, corrected by hand: not counted, so it is said"""
        self._book("out_invoice", self.customer_nl, 100, self.tax["btw_21"])
        tag = self.env["account.account.tag"].search(
            [("name", "=", "1d (BTW)"), ("country_id.code", "=", "NL")], limit=1
        )
        self.assertTrue(tag)
        accounts = self.company_data
        entry = self.env["account.move"].create(
            {
                "date": date(2026, 3, 31),
                "line_ids": [
                    Command.create(
                        {
                            "account_id": accounts["default_account_revenue"].id,
                            "balance": -42.0,
                            "tax_tag_ids": [Command.set(tag.ids)],
                        }
                    ),
                    Command.create(
                        {
                            "account_id": accounts["default_account_expense"].id,
                            "balance": 42.0,
                        }
                    ),
                ],
            }
        )
        statement = self._statement()
        self.assertTrue(statement.pan_ready, "a draft is no entry yet")
        entry.action_post()
        statement.statement_update()
        for basis in (False, True):
            self.company.l10n_nl_tax_invoice_basis = basis
            statement.invalidate_recordset()
            self.assertFalse(statement.pan_ready)
            self.assertIn(entry.name, statement.pan_check_messages)
        self.assertIn("1d VAT: 42.00", statement.pan_check_messages)
        statement.post()
        self.assertIn(entry.name, statement.pan_check_messages)

    def _by_hand(self, day, **grids):
        """An entry with only tax grids: {"1a (BTW)": balance}"""
        Tag = self.env["account.account.tag"]
        account = self.company_data["default_account_revenue"]
        lines = [
            Command.create(
                {
                    "account_id": account.id,
                    "balance": balance,
                    "tax_tag_ids": [
                        Command.set(
                            Tag.search(
                                [("name", "=", name), ("country_id.code", "=", "NL")]
                            ).ids
                        )
                    ],
                }
            )
            for name, balance in grids.items()
        ]
        lines.append(
            Command.create({"account_id": account.id, "balance": -sum(grids.values())})
        )
        entry = self.env["account.move"].create({"date": day, "line_ids": lines})
        entry.action_post()
        return entry

    def test_following_the_advice_gives_the_right_return(self):
        """What the list says to add, added to our amounts, is Odoo's own report"""
        self._book_quarter()
        names = self.env["account.account.tag"].search(
            [("applicability", "=", "taxes"), ("country_id.code", "=", "NL")]
        )
        names = [
            n for n in names.mapped("name") if not n.startswith(("5d", "5e", "5f"))
        ]
        self.assertGreater(len(names), 15)
        self._by_hand(
            date(2026, 3, 31),
            **{name: (-1) ** n * (100.0 + 7 * n) for n, name in enumerate(names)},
        )
        statement = self._statement()
        self.assertNotIn("Set the tax", statement.pan_check_messages)
        statement.pan_compare_update()
        advice = statement._pan_per_rubriek(statement._pan_tagged_by_hand())
        checked = 0
        for line in statement.pan_compare_line_ids:
            column = "btw" if line.column == "btw" else "omzet"
            amount, _moves = advice.get((line.code, column), (0.0, None))
            if not amount:
                continue
            checked += 1
            self.assertAlmostEqual(
                line.amount_ours + amount, line.amount_odoo, 2, (line.code, column)
            )
            what = "VAT" if column == "btw" else "turnover"
            self.assertIn(
                f"{line.code} {what}: {formatLang(self.env, amount)} (",
                statement.pan_check_messages,
            )
        # The form has no box for VAT at 1e
        self.assertRegex(
            statement.pan_check_messages, r"1e VAT: .* There is no such box"
        )
        del advice["1e", "btw"]
        self.assertEqual(checked, len(advice))
        self.assertGreater(checked, 14)

    def test_a_tax_grid_in_a_quarter_that_was_filed(self):
        """Named once: in the return of its own period, or in the next one"""
        self._book("out_invoice", self.customer_nl, 100, self.tax["btw_21"])
        grid = {"1a (BTW)": -300.0}
        told = self._by_hand(date(2026, 3, 1), **grid)
        first = self._statement()
        self.assertIn(told.name, first.pan_check_messages)
        first.post()
        self.assertEqual(told.l10n_nl_vat_statement_id, first)
        turnover = first.line_ids.filtered(lambda ln: ln.code == "1a").omzet
        self.assertEqual(turnover, 100.0)
        self.company.tax_lock_date = False  # set by pan_l10n_nl_tax_closing, when there
        late = self._by_hand(date(2026, 3, 2), **grid)

        def following(quarter):
            start = date(2026, 1 + 3 * quarter, 1)
            made = self.env["l10n.nl.vat.statement"].create(
                {
                    "from_date": start,
                    "to_date": start + relativedelta(months=3, days=-1),
                }
            )
            made.statement_update()
            return made

        second = following(1)
        self.assertFalse(second.pan_ready)
        self.assertNotIn(told.name, second.pan_check_messages)
        self.assertIn(
            f"1a VAT: 300.00 from before this period ({late.name})",
            second.pan_check_messages,
        )
        second.post()
        self.assertIn(late.name, second.pan_check_messages, "it stays to be read")
        third = following(2)
        self.assertTrue(third.pan_ready, third.pan_check_messages)
        second.reset()
        self.assertIn(late.name, second.pan_check_messages)

    def test_open_points_on_paper_and_at_posting(self):
        self._book("out_invoice", self.customer_nl, 100, self.tax["btw_21"])
        fine = self._statement()
        self.assertTrue(fine.pan_ready)
        self.assertIsNone(fine.pan_confirm_post())
        self.assertEqual(fine.state, "posted")
        fine.reset()
        self.company.tax_lock_date = False  # set by pan_l10n_nl_tax_closing, when there
        entry = self._by_hand(date(2026, 3, 1), **{"1a (BTW)": -300.0})
        fine.statement_update()
        fine.invalidate_recordset()

        def printed():
            Report = self.env["ir.actions.report"]
            html = Report._render_qweb_html(
                "l10n_nl_tax_statement.report_tax_statement", fine.ids
            )[0].decode()
            content = (
                self.env["report.l10n_nl_tax_statement.report_tax_statement_xlsx"]
                .with_context(active_model=fine._name)
                .create_xlsx_report(fine.ids, {})[0]
            )
            sheet = openpyxl.load_workbook(io.BytesIO(content)).active
            cells = [str(cell.value) for row in sheet.iter_rows() for cell in row]
            return html, "\n".join(cells)

        for step, state in (("post", "posted"), ("finalize", "final")):
            action = getattr(fine, f"pan_confirm_{step}")()
            self.assertNotEqual(fine.state, state, "it asks first")
            wizard = self.env[action["res_model"]].browse(action["res_id"])
            self.assertIn("1a VAT: 300.00", wizard.messages)
            for text in printed():
                self.assertIn(f"1a VAT: 300.00 ({entry.name})", text)
            wizard.confirm()
            self.assertEqual(fine.state, state)
        for text in printed():
            self.assertIn("1a VAT: 300.00", text)

    def test_the_dialog_of_another_company(self):
        """The open points of a return are for who may read the return"""
        self._by_hand(date(2026, 3, 1), **{"1a (BTW)": -300.0})
        statement = self._statement()
        other = self.env["res.company"].create(
            {"name": "Another company", "country_id": self.env.ref("base.nl").id}
        )
        user = new_test_user(
            self.env,
            login="pan_vat_other",
            groups="base.group_user,account.group_account_user",
            company_id=other.id,
            company_ids=other.ids,
        )
        vals = {"statement_id": statement.id, "step": "post"}
        Confirm = self.env["pan.l10n.nl.vat.confirm"]
        self.assertIn("300.00", Confirm.create(vals).messages)
        with self.assertRaises(AccessError):
            Confirm.with_user(user).create(vals)
        with self.assertRaises(AccessError):
            Confirm.with_user(user).new(vals).messages  # noqa: B018
        own = self.env["l10n.nl.vat.statement"].create(
            {
                "company_id": other.id,
                "from_date": date(2026, 1, 1),
                "to_date": date(2026, 3, 31),
            }
        )
        wizard = Confirm.with_user(user).create({**vals, "statement_id": own.id})
        with self.assertRaises(AccessError):
            wizard.write({"statement_id": statement.id})
        # one that got there in another way
        wizard = Confirm.with_user(user).sudo().create(vals).sudo(False)
        self.env.invalidate_all()
        with self.assertRaises(AccessError):
            wizard.read(["messages"])
        with self.assertRaises(AccessError):
            wizard.confirm()
        self.assertEqual(statement.state, "draft")

    def test_what_each_role_can_do(self):
        """Filing is the work of the bookkeeper. Who only reads has the menu, and who makes
        invoices does not."""
        self._book_quarter()
        self._by_hand(date(2026, 3, 1), **{"1a (BTW)": -300.0})
        for role, can in (
            ("invoice", False),
            ("readonly", False),
            ("user", True),
            ("manager", True),
        ):
            user = new_test_user(
                self.env,
                login=f"pan_vat_{role}",
                groups=f"base.group_user,account.group_account_{role}",
                company_id=self.company.id,
                company_ids=self.company.ids,
            )
            seen = self.env["ir.ui.menu"].with_user(user).load_menus(False)
            for menu in ("dutch_vat_return", "dutch_audit_file"):
                menu = self.env.ref(f"pan_l10n_nl_books.menu_{menu}")
                self.assertEqual(
                    menu.id in seen, can or role == "readonly", (role, menu.name)
                )
            env = self.env(user=user)
            if not can:
                with self.assertRaises(AccessError):
                    env["l10n.nl.vat.statement"].create({})
                continue
            form = Form(env["l10n.nl.vat.statement"])
            form.from_date = date(2026, 1, 1)
            form.to_date = date(2026, 3, 31)
            statement = form.save()
            statement.statement_update()
            statement.pan_icp_update()
            statement.pan_compare_update()
            self.assertEqual(statement.pan_icp_total, 1050.00)
            action = statement.pan_confirm_post()
            env[action["res_model"]].browse(action["res_id"]).confirm()
            self.assertEqual(statement.state, "posted")
            statement.reset()
            statement.unlink()
            export = env["xaf.auditfile.export"].create(
                {"date_start": date(2026, 1, 1), "date_end": date(2026, 3, 31)}
            )
            self.env.flush_all()
            export.button_generate()
            self.assertTrue(export.auditfile_success, role)

    def test_the_period_of_a_new_return(self):
        Statement = self.env["l10n.nl.vat.statement"]

        def proposed():
            form = Form(Statement)
            return form.from_date, form.to_date, form.name

        with freeze_time("2026-05-20"):
            start, end, name = proposed()
            self.assertEqual((start, end), (date(2026, 1, 1), date(2026, 3, 31)))
            self.assertIn("2026-01-01 2026-03-31", name)
            for old, expected in (
                (("2024-01-01", "2024-12-31"), ("2025-01-01", "2025-12-31")),
                (("2025-10-01", "2025-12-31"), ("2026-01-01", "2026-03-31")),
                (("2026-01-01", "2026-01-31"), ("2026-02-01", "2026-02-28")),
            ):
                made = Statement.create({"from_date": old[0], "to_date": old[1]})
                self.assertIn(" ".join(old), made.name)
                self.assertEqual(
                    tuple(map(str, proposed()[:2])), expected, "after the last one"
                )
                self.assertIn(" ".join(expected), proposed()[2])

    def test_a_period_once(self):
        self._book("out_invoice", self.customer_nl, 100, self.tax["btw_21"])
        first = self._statement()
        first.post()
        for start, end in (
            (date(2026, 1, 1), date(2026, 3, 31)),
            (date(2026, 3, 1), date(2026, 3, 31)),
            (date(2026, 3, 31), date(2026, 6, 30)),
        ):
            again = self.env["l10n.nl.vat.statement"].create(
                {"from_date": start, "to_date": end}
            )
            for step in ("pan_confirm_post", "post"):
                with self.assertRaisesRegex(UserError, "is posted for this period"):
                    getattr(again, step)()
            self.assertEqual(again.state, "draft")
            again.unlink()
        # The way to correct it
        first.reset()
        first.statement_update()
        first.post()
        after = self.env["l10n.nl.vat.statement"].create(
            {"from_date": date(2026, 4, 1), "to_date": date(2026, 6, 30)}
        )
        after.post()
        again = first.copy({"name": "Again"})
        first.finalize()
        with self.assertRaisesRegex(UserError, "is final for this period"):
            again.post()
        other = self._create_company(
            name="Other", country_id=self.env.ref("base.nl").id
        )
        self.env.user.company_ids |= other
        own = (
            self.env["l10n.nl.vat.statement"]
            .with_company(other)
            .create(
                {
                    "company_id": other.id,
                    "from_date": date(2026, 1, 1),
                    "to_date": date(2026, 3, 31),
                }
            )
        )
        own.post()
        self.assertEqual(own.state, "posted")

    def test_a_period_once_in_a_fiscal_unit(self):
        other = self._create_company(
            name="Other", country_id=self.env.ref("base.nl").id
        )
        self.env.user.company_ids |= other
        unit = self._statement()
        unit.write(
            {
                "multicompany_fiscal_unit": True,
                "fiscal_unit_company_ids": [Command.set((self.company | other).ids)],
            }
        )
        unit.with_context(allowed_company_ids=(self.company | other).ids).post()
        self.assertIn(other, unit.fiscal_unit_company_ids)
        own = (
            self.env["l10n.nl.vat.statement"]
            .with_company(other)
            .create(
                {
                    "company_id": other.id,
                    "from_date": date(2026, 1, 1),
                    "to_date": date(2026, 3, 31),
                }
            )
        )
        with self.assertRaisesRegex(UserError, "is posted for this period"):
            own.post()

    def test_title_with_a_period_given(self):
        form = Form(
            self.env["l10n.nl.vat.statement"].with_context(
                default_from_date="2026-04-01", default_to_date="2026-06-30"
            )
        )
        self.assertIn("2026-04-01 2026-06-30", form.name)

    def test_note_on_a_return_with_the_old_sign(self):
        """The upgrade says it, and does not touch a posted return"""
        self._book("out_invoice", self.customer_nl, 100, self.tax["btw_21"])
        self._book("in_refund", self.vendor_de, 100, self.tax["btw_I_21"])
        fine = self._statement()
        fine.post()
        script = runpy.run_path(
            file_path("pan_l10n_nl_books/migrations/19.0.1.4.0/post-migrate.py")
        )
        before = len(fine.message_ids)
        script["migrate"](self.env.cr, "19.0.1.3.0")
        fine.invalidate_recordset()
        self.assertEqual(len(fine.message_ids), before)

        line = fine.line_ids.filtered(lambda ln: ln.code == "4b")
        self.env.cr.execute(
            "UPDATE l10n_nl_vat_statement_line SET omzet = -omzet WHERE id = %s",
            [line.id],
        )
        self.env.invalidate_all()
        amounts = [(ln.code, ln.omzet, ln.btw) for ln in fine.line_ids]
        script["migrate"](self.env.cr, "19.0.1.3.0")
        self.env.invalidate_all()
        self.assertEqual(len(fine.message_ids), before + 1)
        self.assertRegex(fine.message_ids[0].body, r"4b 100.00 -&gt; -100.00")
        self.assertEqual([(ln.code, ln.omzet, ln.btw) for ln in fine.line_ids], amounts)
        self.assertEqual(fine.state, "posted")

    def test_filing_rules(self):
        self.assertEqual(filing.whole_euros(10.99, "payable"), 10)
        self.assertEqual(filing.whole_euros(-10.01, "payable"), -11)
        self.assertEqual(filing.whole_euros(10.01, "deductible"), 11)
        self.assertEqual(filing.whole_euros(10.50, "neutral"), 11)
        self.assertEqual(filing.whole_euros(-10.50, "neutral"), -11)
        self.assertEqual(filing.icp_deadline(date(2026, 1, 31)), date(2026, 2, 28))
        self.assertEqual(filing.icp_deadline(date(2026, 12, 31)), date(2027, 1, 31))
        self.assertEqual(filing.icp_kind("3bg (omzet)"), "goods")
        self.assertEqual(filing.icp_kind("-3bs (omzet)"), "services")
        self.assertEqual(filing.icp_kind("3bt (omzet)"), "abc")
        self.assertIsNone(filing.icp_kind("3a (omzet)"))

    def test_xaf_audit_file(self):
        self._book_quarter()
        export = self.env["xaf.auditfile.export"].create(
            {
                "name": "Q1 2026",
                "company_id": self.company.id,
                "date_start": date(2026, 1, 1),
                "date_end": date(2026, 3, 31),
            }
        )
        export.button_generate()
        self.assertTrue(export.auditfile_success)
        archive = zipfile.ZipFile(io.BytesIO(base64.b64decode(export.auditfile)))
        root = etree.fromstring(archive.read(archive.namelist()[0]))
        ns = {
            "x": "http://www.odb.belastingdienst.nl/Belastingdienst/BCPP/1.1/structures/XmlauditfileXAF_4.0"
        }
        self.assertEqual(
            root.findtext("x:company/x:taxRegIdent", namespaces=ns), "NL000099998B57"
        )
        transactions = root.find("x:company/x:transactions", namespaces=ns)
        moves = self.env["account.move.line"].search(
            [
                ("company_id", "=", self.company.id),
                ("parent_state", "=", "posted"),
                ("date", ">=", "2026-01-01"),
                ("date", "<=", "2026-03-31"),
            ]
        )
        self.assertEqual(
            int(transactions.findtext("x:linesCount", namespaces=ns)), len(moves)
        )
        self.assertEqual(
            float(transactions.findtext("x:totalDebit", namespaces=ns)),
            float(transactions.findtext("x:totalCredit", namespaces=ns)),
        )

    def test_each_company_its_own(self):
        """An accountant of another company sees no return, no customer on it, no file."""
        self._book_quarter()
        statement = self._statement()
        export = self.env["xaf.auditfile.export"].create(
            {
                "name": "Q1 2026",
                "company_id": self.company.id,
                "date_start": date(2026, 1, 1),
                "date_end": date(2026, 3, 31),
            }
        )
        other = self.env["res.company"].create({"name": "Other company"})
        stranger, own = (
            new_test_user(
                self.env,
                login=f"pan_accountant_{company.id}",
                groups="base.group_user,account.group_account_manager",
                company_id=company.id,
                company_ids=company.ids,
            )
            for company in (other, self.company)
        )
        self.assertTrue(statement.pan_icp_line_ids)
        for record in (statement, statement.pan_icp_line_ids[0], export):
            found = self.env[record._name].with_user(own).search([])
            self.assertIn(record, found)
            self.assertFalse(self.env[record._name].with_user(stranger).search([]))

    def test_second_company_only(self):
        """An accountant of this company alone makes the return, the ICP and the file."""
        self._book_quarter()
        user = new_test_user(
            self.env,
            login="pan_second_company",
            groups="base.group_user,account.group_account_manager",
            company_id=self.company.id,
            company_ids=self.company.ids,
        )
        self.assertNotEqual(self.company, self.env.ref("base.main_company"))
        env = self.env(user=user, context={"allowed_company_ids": self.company.ids})
        statement = env["l10n.nl.vat.statement"].create(
            {"from_date": date(2026, 1, 1), "to_date": date(2026, 3, 31)}
        )
        statement.statement_update()
        self.assertEqual(statement.pan_icp_total, 1050.0)
        self.assertFalse(statement.pan_check_messages)

    def test_one_menu_per_screen(self):
        ours = self.env.ref("pan_l10n_nl_books.menu_dutch_audit_file")
        theirs = self.env.ref("l10n_nl_xaf_auditfile_export.menu_auditfiles")
        self.assertEqual(ours.action, theirs.action)
        self.assertIn(theirs.id, self.env["ir.ui.menu"]._load_menus_blacklist())
        ours.unlink()
        self.assertNotIn(theirs.id, self.env["ir.ui.menu"]._load_menus_blacklist())

    def test_upgrade_after_a_menu_was_deleted(self):
        name = "pan_l10n_nl_books"
        for menu in ("menu_dutch_audit_file", "menu_dutch_vat_return"):
            self.env.ref(f"{name}.{menu}").unlink()
        self.env.ref("account_financial_report.action_trial_balance_wizard").unlink()
        for path in self.env["ir.module.module"].get_module_info(name)["data"]:
            convert_file(self.env, name, path, {}, mode="update")
        for menu in ("menu_dutch_audit_file", "menu_dutch_vat_return"):
            self.assertFalse(
                self.env.ref(f"{name}.{menu}", raise_if_not_found=False), menu
            )

    def _old_menus(self):
        """As 19.0.1.6 had them: a heading of our own, and the ledgers again"""
        Menu = self.env["ir.ui.menu"]
        heading = Menu.create(
            {
                "name": "Netherlands",
                "parent_id": self.env.ref("account.menu_finance_reports").id,
            }
        )
        copies = Menu.create(
            [{"name": name, "parent_id": heading.id} for name in ("Ledger", "Trial")]
        )
        for name, menu in zip(
            ("bookkeeping", "general_ledger", "trial_balance"),
            heading + copies,
            strict=True,
        ):
            self.env["ir.model.data"]._update_xmlids(
                [{"xml_id": f"pan_l10n_nl_books.menu_dutch_{name}", "record": menu}]
            )
        returns = self.env.ref("pan_l10n_nl_books.menu_dutch_vat_return")
        files = self.env.ref("pan_l10n_nl_books.menu_dutch_audit_file")
        for menu, sequence in ((returns, 10), (files, 20)):
            menu.write(
                {
                    "parent_id": heading.id,
                    "sequence": sequence,
                    "group_ids": [Command.clear()],
                }
            )
        return heading, copies, returns, files

    def _migrate_menus(self):
        path = "pan_l10n_nl_books/migrations/19.0.1.7.0/post-migrate.py"
        runpy.run_path(file_path(path))["_menus_to_taxes"](self.env)

    def test_upgrade_puts_the_returns_together(self):
        heading, copies, returns, files = self._old_menus()
        self._migrate_menus()
        self.assertFalse((heading + copies).exists())
        taxes = self.env.ref("account.account_reports_taxes_and_fiscal_menu")
        self.assertEqual((returns + files).parent_id, taxes)
        self.assertEqual((returns.sequence, files.sequence), (10, 50))
        user = new_test_user(
            self.env,
            login="pan_invoices_only",
            groups="base.group_user,account.group_account_invoice",
        )
        seen = self.env["ir.ui.menu"].with_user(user).load_menus(False)
        self.assertFalse({returns.id, files.id} & set(seen))

    def test_upgrade_leaves_what_was_moved(self):
        heading, _copies, returns, files = self._old_menus()
        above = self.env.ref("account.menu_finance")
        returns.parent_id = above
        own = self.env["ir.ui.menu"].create({"name": "Own", "parent_id": heading.id})
        self._migrate_menus()
        self.assertEqual(returns.parent_id, above)
        self.assertNotEqual(files.parent_id, heading)
        self.assertEqual(own.parent_id, heading)
        self.assertTrue(heading.exists())

    def test_upgrade_after_the_heading_was_moved_or_deleted(self):
        heading, copies, returns, _files = self._old_menus()
        heading.parent_id = self.env.ref("account.menu_finance")
        self._migrate_menus()
        self.assertEqual(returns.parent_id, heading)
        self.assertEqual(copies.exists(), copies)
        heading.unlink()
        self._migrate_menus()

    def test_words(self):
        """Nothing was sent when a return is posted"""
        self.env["base.language.install"].create(
            {"lang_ids": self.env.ref("base.lang_nl").ids}
        ).lang_install()
        field = self.env["l10n.nl.vat.statement"].with_context(lang="nl_NL")
        states = dict(field.fields_get(["state"])["state"]["selection"])
        self.assertEqual(states["posted"], "Geboekt")
        self.assertEqual(states["final"], "Ingediend")
        menu = self.env.ref("pan_l10n_nl_books.menu_dutch_vat_return")
        self.assertEqual(menu.with_context(lang="nl_NL").name, "Btw-aangiften en ICP")
        said = code_translations.get_python_translations(
            "l10n_nl_tax_statement", "nl_NL"
        )
        self.assertFalse([text for text in said.values() if "ingezonden" in text])

    def test_a_late_one_stop_shop_sale(self):
        """Is on the OSS return, so nothing is left out here"""
        if not self.env.ref("l10n_eu_oss.tag_oss", raise_if_not_found=False):
            self.skipTest("Needs l10n_eu_oss")
        self.company._map_eu_taxes()
        abroad = self.env["account.fiscal.position"].search(
            [
                ("company_id", "=", self.company.id),
                ("country_id", "=", self.env.ref("base.de").id),
                ("tax_ids.repartition_line_ids.tag_ids.name", "=", "OSS"),
            ],
            limit=1,
        )
        tax = abroad.map_tax(self.tax["btw_21"])
        self.assertNotEqual(tax, self.tax["btw_21"])
        self._book("out_invoice", self.customer_nl, 100, self.tax["btw_21"])
        self._statement().post()
        self.company.tax_lock_date = False  # set by pan_l10n_nl_tax_closing, when there
        self._book("out_invoice", self.customer_de, 50, tax, date(2026, 3, 1))

        second = self.env["l10n.nl.vat.statement"].create(
            {"from_date": date(2026, 4, 1), "to_date": date(2026, 6, 30)}
        )
        second.statement_update()
        self.assertNotIn("on no return", second.pan_check_messages or "")
        home = self._book("out_invoice", self.customer_nl, 70, self.tax["btw_21"])
        second.invalidate_recordset()
        self.assertIn("1 entries", second.pan_check_messages)
        self.assertIn(home.name, second.pan_check_messages)

    def test_left_out_of_every_return(self):
        """History from before the first return is reported elsewhere. What was posted
        later in a period that is closed is told, however old it is."""
        old = self._book(
            "out_invoice", self.customer_nl, 70, self.tax["btw_21"], date(2022, 5, 1)
        )
        first = self.env["l10n.nl.vat.statement"].create(
            {"from_date": date(2024, 1, 1), "to_date": date(2024, 3, 31)}
        )
        first.statement_update()
        self.assertFalse(first.pan_check_messages, "years of history are no warning")
        first.post()
        late = self._book(
            "out_invoice", self.customer_nl, 100, self.tax["btw_21"], date(2024, 2, 1)
        )
        self._book("out_invoice", self.customer_nl, 10, self.tax["btw_21"])
        statement = self._statement()
        self.assertFalse(statement.pan_ready)
        self.assertIn(late.name, statement.pan_check_messages)
        self.assertIn("1a VAT 21.00, 1a turnover 100.00", statement.pan_check_messages)
        self.assertNotIn(old.name, statement.pan_check_messages)

        statement.unreported_move_from_date = date(2024, 1, 1)
        statement.add_all_undeclared_invoices()
        statement.statement_update()
        statement.invalidate_recordset()
        self.assertTrue(statement.pan_ready, statement.pan_check_messages)
        statement.post()
        following = self.env["l10n.nl.vat.statement"].create(
            {"from_date": date(2026, 4, 1), "to_date": date(2026, 6, 30)}
        )
        following.statement_update()
        self.assertTrue(following.pan_ready, following.pan_check_messages)

    def test_older_than_the_first_return_and_entered_later(self):
        first = self.env["l10n.nl.vat.statement"].create(
            {"from_date": date(2024, 1, 1), "to_date": date(2024, 3, 31)}
        )
        first.statement_update()
        first.post()
        late = self._book(
            "out_invoice", self.customer_nl, 100, self.tax["btw_21"], date(2023, 12, 1)
        )
        self.env.flush_all()
        self.env.cr.execute(
            "UPDATE account_move SET create_date = %s + interval '1 day' WHERE id = %s",
            [first.date_posted, late.id],
        )
        self.env.invalidate_all()
        statement = self._statement()
        self.assertFalse(statement.pan_ready)
        self.assertIn(late.name, statement.pan_check_messages)

    def test_xaf_archived_account_and_subsection(self):
        account = self.company_data["default_account_revenue"].copy(
            {"name": "Old shop", "code": "899999"}
        )
        invoice = self.env["account.move"].create(
            {
                "move_type": "out_invoice",
                "partner_id": self.customer_nl.id,
                "invoice_date": date(2026, 2, 10),
                "invoice_line_ids": [
                    Command.create({"display_type": "line_section", "name": "A"}),
                    Command.create({"display_type": "line_subsection", "name": "B"}),
                    Command.create({"display_type": "line_note", "name": "C"}),
                    Command.create(
                        {
                            "name": "Chairs",
                            "price_unit": 100,
                            "account_id": account.id,
                            "tax_ids": [Command.set(self.tax["btw_21"].ids)],
                        }
                    ),
                ],
            }
        )
        invoice.action_post()
        account.active = False
        export = self.env["xaf.auditfile.export"].create(
            {
                "name": "Q1 2026",
                "company_id": self.company.id,
                "date_start": date(2026, 1, 1),
                "date_end": date(2026, 3, 31),
            }
        )
        self.env.flush_all()  # the counts are read with SQL
        export.button_generate()
        self.assertTrue(export.auditfile_success)
        archive = zipfile.ZipFile(io.BytesIO(base64.b64decode(export.auditfile)))
        root = etree.fromstring(archive.read(archive.namelist()[0]))
        ns = {
            "x": "http://www.odb.belastingdienst.nl/Belastingdienst/BCPP/1.1/structures/XmlauditfileXAF_4.0"
        }
        ledger = root.xpath("//x:ledgerAccount/x:accID/text()", namespaces=ns)
        used = [line.text for line in root.xpath("//x:trLine/x:accID", namespaces=ns)]
        self.assertIn("899999", ledger)
        self.assertFalse(set(used) - set(ledger), "an account that is not on the list")
        self.assertEqual(len(used), 3)
        self.assertEqual(root.findtext(".//x:transactions/x:linesCount", None, ns), "3")

    def test_cash_basis(self):
        """Kasstelsel: the VAT is owed when the customer pays."""
        wait = self.env["account.account"].create(
            {
                "name": "VAT not received yet",
                "code": "159999",
                "account_type": "liability_current",
                "reconcile": True,
            }
        )
        self.company.tax_exigibility = True
        tax = self.tax["btw_21"]
        tax.write(
            {"tax_exigibility": "on_payment", "cash_basis_transition_account_id": wait}
        )
        invoice = self._book("out_invoice", self.customer_nl, 1000, tax)
        first = self._statement()
        amounts = {ln.code: (ln.omzet, ln.btw) for ln in first.line_ids}
        self.assertEqual(amounts["1a"], (0.0, 0.0))
        self.assertTrue(first.pan_ready, first.pan_check_messages)
        first.post()

        bank = self.env["account.bank.statement.line"].create(
            {
                "journal_id": self.company_data["default_journal_bank"].id,
                "date": date(2026, 5, 6),
                "payment_ref": invoice.name,
                "partner_id": self.customer_nl.id,
                "amount": 1210.0,
            }
        )
        _liquidity, suspense, _other = bank._seek_for_lines()
        item = invoice.line_ids.filtered(lambda ln: ln.display_type == "payment_term")
        suspense.account_id = item.account_id
        (suspense + item).reconcile()
        self.assertEqual(invoice.payment_state, "paid")
        second = self.env["l10n.nl.vat.statement"].create(
            {"from_date": date(2026, 4, 1), "to_date": date(2026, 6, 30)}
        )
        second.statement_update()
        amounts = {ln.code: (ln.omzet, ln.btw) for ln in second.line_ids}
        self.assertEqual(amounts["1a"], (1000.0, 210.0))
        self.assertTrue(second.pan_ready, second.pan_check_messages)
