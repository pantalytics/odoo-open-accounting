# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""Branches with and without a VAT number of their own. Amounts by hand, against SQL."""

from datetime import date

from freezegun import freeze_time

from odoo import Command
from odoo.exceptions import UserError, ValidationError
from odoo.tests import new_test_user, tagged

from .common import DutchBooksCommon

Q1 = (date(2026, 1, 1), date(2026, 3, 31))
Q2 = (date(2026, 4, 1), date(2026, 6, 30))


@tagged("post_install", "-at_install")
@freeze_time("2026-07-10")
class TestVatBranches(DutchBooksCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        Company = cls.env["res.company"]
        # Nobody filled in the country of these two
        cls.north = Company.create({"name": "North", "parent_id": cls.company.id})
        cls.village = Company.create({"name": "Village", "parent_id": cls.north.id})
        cls.own = Company.create(
            {
                "name": "Own Number",
                "parent_id": cls.company.id,
                "country_id": cls.env.ref("base.nl").id,
                "vat": "NL123456782B90",
            }
        )
        cls.env.user.company_ids |= cls.north | cls.village | cls.own
        cls.cr.precommit.run()

    def sell(self, company, amount, tax="btw_21", day=date(2026, 2, 10), partner=None):
        move = (
            self.env["account.move"]
            .with_company(company)
            .create(
                {
                    "move_type": "out_invoice",
                    "company_id": company.id,
                    "partner_id": (partner or self.customer_nl).id,
                    "invoice_date": day,
                    "date": day,
                    "invoice_line_ids": [
                        Command.create(
                            {
                                "name": "Hours",
                                "price_unit": amount,
                                "tax_ids": [Command.set(self.tax[tax].ids)],
                            }
                        )
                    ],
                }
            )
        )
        move.action_post()
        return move

    def make_return(self, period=Q1, company=None, update=True):
        """With only its own company selected"""
        company = company or self.company
        statement = (
            self.env["l10n.nl.vat.statement"]
            .with_context(allowed_company_ids=company.ids)
            .create({"from_date": period[0], "to_date": period[1]})
        )
        if update:
            statement.statement_update()
        self.refresh()
        return statement

    def refresh(self):
        self.env.flush_all()
        self.env.invalidate_all()

    def box(self, statement, code):
        line = statement.line_ids.filtered(lambda ln: ln.code == code)
        return (line.omzet, line.btw)

    def without_branches(self, statement):
        """As the version before made it"""
        self.env.cr.execute(
            "DELETE FROM pan_l10n_nl_vat_statement_branch_rel WHERE statement_id = %s",
            [statement.id],
        )
        statement.write(
            {
                "multicompany_fiscal_unit": False,
                "fiscal_unit_company_ids": [Command.clear()],
            }
        )
        self.refresh()

    def booked(self, statement):
        self.env.flush_all()
        self.env.cr.execute(
            """SELECT company_id, COUNT(*) FROM account_move
                WHERE l10n_nl_vat_statement_id = %s GROUP BY 1""",
            [statement.id],
        )
        return dict(self.env.cr.fetchall())

    def test_who_reports_with_whom(self):
        Company = self.env["res.company"]
        same = Company.create(
            {
                "name": "Same Number",
                "parent_id": self.own.id,
                "vat": "nl 0000.99998 b57",
            }
        )
        below = Company.create({"name": "Below", "parent_id": self.own.id, "vat": "/"})
        self.assertEqual(same._pan_btw_company(), self.company)
        self.assertEqual(below._pan_btw_company(), self.own)
        self.assertEqual(self.village._pan_btw_company(), self.company)
        self.assertEqual(
            self.company._pan_btw_companies(),
            self.company | self.north | self.village | same,
        )
        self.assertEqual(self.own._pan_btw_companies(), self.own | below)

    def test_one_return(self):
        self.sell(self.company, 1000)
        self.sell(self.north, 5000)
        self.sell(self.village, 200, "btw_9")
        self.sell(self.own, 7000)
        self.sell(self.north, 300, "btw_X0_producten", partner=self.customer_de)
        self.sell(self.company, 40, "btw_X0_producten", partner=self.customer_de)
        self.sell(self.own, 11, "btw_X0_producten", partner=self.customer_de)
        statement = self.make_return()
        self.assertEqual(self.box(statement, "1a"), (6000, 1260))
        self.assertEqual(self.box(statement, "1b"), (200, 18))
        self.assertEqual(self.box(statement, "3b")[0], 340)
        # The declaration has one VAT number, so one line for the customer
        [icp] = statement.pan_icp_line_ids
        self.assertEqual((icp.company_id, icp.amount_goods), (self.company, 340))
        self.assertTrue(statement.pan_ready, statement.pan_check_messages)
        self.assertEqual(statement.pan_filing_total, 1278)
        statement.pan_compare_update()
        self.assertTrue(statement.pan_compare_equal)
        statement.post()
        self.assertEqual(
            self.booked(statement),
            {self.company.id: 2, self.north.id: 2, self.village.id: 1},
        )
        other = self.make_return(company=self.own)
        self.assertEqual(self.box(other, "1a"), (7000, 1470))
        self.assertEqual(self.box(other, "3b")[0], 11)
        self.assertFalse(other.fiscal_unit_company_ids)
        self.assertTrue(other.pan_ready, other.pan_check_messages)
        # Reset, something late, and again
        statement.reset()
        self.assertEqual(self.booked(statement), {})
        self.company.tax_lock_date = self.north.tax_lock_date = False
        self.sell(self.village, 100)
        statement.statement_update()
        self.refresh()
        self.assertEqual(self.box(statement, "1a"), (6100, 1281))
        statement.post()
        self.assertEqual(self.booked(statement)[self.village.id], 2)

    def test_late_in_a_locked_quarter(self):
        self.sell(self.company, 1000)
        self.make_return().post()
        self.company.tax_lock_date = Q1[1]
        late = self.sell(self.village, 500)
        self.assertGreater(late.date, Q1[1])
        second = self.make_return(Q2)
        self.assertIn(late.name, second.pan_check_messages)
        second.add_all_undeclared_invoices()
        second.statement_update()
        self.refresh()
        self.assertEqual(self.box(second, "1a"), (500, 105))
        self.assertTrue(second.pan_ready, second.pan_check_messages)

    def test_a_draft_from_before(self):
        """Update brings the branches, and nobody posts without them"""
        self.sell(self.company, 1000)
        statement = self.make_return()
        self.without_branches(statement)
        self.assertTrue(statement.pan_ready, statement.pan_check_messages)
        sale = self.sell(self.north, 5000)
        self.refresh()
        self.assertIn(sale.name, statement.pan_check_messages)
        with self.assertRaisesRegex(UserError, "Press Update"):
            statement.post()
        statement.statement_update()
        self.refresh()
        self.assertEqual(self.box(statement, "1a"), (6000, 1260))
        self.assertTrue(statement.pan_ready, statement.pan_check_messages)

    def test_a_posted_one_from_before(self):
        """It stays as it was filed, and says what is on no return. The next one asks."""
        self.sell(self.company, 1000)
        statement = self.make_return()
        self.without_branches(statement)
        statement.post()
        sale = self.sell(self.north, 5000)
        self.refresh()
        statement._pan_set_companies()
        self.assertFalse(statement.fiscal_unit_company_ids)
        self.assertEqual(self.box(statement, "1a"), (1000, 210))
        self.assertIn("North has no VAT number", statement.pan_check_messages)
        self.assertIn(sale.name, statement.pan_check_messages)
        second = self.make_return(Q2)
        self.assertIn(sale.name, second.pan_check_messages)
        second.add_all_undeclared_invoices()
        second.statement_update()
        second.post()
        self.refresh()
        self.assertEqual(self.box(second, "1a"), (5000, 1050))
        self.assertTrue(statement.pan_ready, statement.pan_check_messages)

    def test_an_archived_branch(self):
        """Nobody can select it, so it is named"""
        self.sell(self.company, 1000)
        sale = self.sell(self.village, 5000)
        self.env.user.company_ids -= self.village
        self.village.active = False
        statement = self.make_return()
        self.assertEqual(self.box(statement, "1a"), (1000, 210))
        self.assertFalse(statement.pan_ready)
        self.assertIn(sale.name, statement.pan_check_messages)
        self.assertEqual(
            statement.pan_confirm_post()["res_model"], "pan.l10n.nl.vat.confirm"
        )

    def test_a_branch_gets_a_number(self):
        self.sell(self.company, 1000)
        self.sell(self.north, 5000)
        self.sell(self.village, 100)
        statement = self.make_return()
        self.assertEqual(self.box(statement, "1a")[0], 6100)
        self.north.vat = "NL000000012B14"
        statement.statement_update()
        self.refresh()
        self.assertEqual(self.box(statement, "1a")[0], 1000)
        self.assertEqual(self.box(self.make_return(company=self.north), "1a")[0], 5100)

    def test_a_branch_in_the_fiscal_unit(self):
        """What the user chose stays, next to the branches"""
        self.sell(self.own, 7000)
        self.sell(self.north, 5000)
        statement = self.make_return(update=False)
        statement.sudo().write(
            {
                "multicompany_fiscal_unit": True,
                "fiscal_unit_company_ids": [Command.link(self.own.id)],
            }
        )
        statement.statement_update()
        self.refresh()
        self.assertEqual(self.box(statement, "1a"), (12000, 2520))

    def test_a_return_of_the_branch(self):
        self.sell(self.company, 1000)
        self.sell(self.north, 5000)
        month = (date(2026, 2, 1), date(2026, 2, 28))
        own = self.make_return(month, self.north)
        self.assertIn(
            f"it is on the return of {self.company.name}", own.pan_check_messages
        )
        # Filed on its own all the same: once is enough
        own.post()
        statement = self.make_return()
        self.assertEqual(self.box(statement, "1a"), (1000, 210))
        # The same period: the return of the company is above it, also when there are two
        self.make_return()
        same = self.make_return(company=self.north)
        self.assertEqual(same.parent_id, statement)
        self.assertFalse(same.line_ids)

    def test_no_access_to_the_branch(self):
        self.sell(self.company, 1000)
        self.sell(self.north, 5000)
        user = new_test_user(
            self.env,
            "boekhouder",
            "account.group_account_user",
            company_id=self.company.id,
            company_ids=[Command.set(self.company.ids)],
        )
        Statement = self.env["l10n.nl.vat.statement"].with_user(user)
        statement = Statement.create({"from_date": Q1[0], "to_date": Q1[1]})
        with self.assertRaisesRegex(UserError, "also of North"):
            statement.statement_update()
        self.refresh()
        self.assertIn("also of North", statement.pan_check_messages)
        statement.web_read(
            {"fiscal_unit_company_ids": {"fields": {"display_name": {}}}}
        )
        user.company_ids |= self.north | self.village
        self.refresh()
        statement.statement_update()
        self.refresh()
        self.assertEqual(self.box(statement, "1a"), (6000, 1260))

    def test_another_country(self):
        abroad = self.env["res.company"].create(
            {
                "name": "Abroad",
                "country_id": self.env.ref("base.be").id,
                "vat": "BE0477472701",
            }
        )
        statement = self.make_return()
        with self.assertRaises(ValidationError):
            statement.write({"fiscal_unit_company_ids": [Command.link(abroad.id)]})
