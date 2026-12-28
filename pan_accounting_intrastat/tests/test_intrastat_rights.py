# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import new_test_user, tagged

from .common import IntrastatCommon


@tagged("post_install", "-at_install")
class TestIntrastatRights(IntrastatCommon):
    def _user(self, group, companies=None):
        companies = companies or self.company
        return new_test_user(
            self.env,
            f"intrastat {group} {len(companies)}",
            f"base.group_user,account.{group}",
            company_id=companies[0].id,
            company_ids=[Command.set(companies.ids)],
        )

    def test_roles(self):
        self._invoice("out_invoice", self.german, [(self.lamp, 4, 50)])
        declaration = self._declaration(gather=False)
        bookkeeper = self._user("group_account_user")
        own = declaration.with_user(bookkeeper)
        own.action_gather()
        own.draft2confirmed()
        own.confirmed2done()
        self.assertEqual(own.total_amount, 200)
        self.env["hs.code"].with_user(bookkeeper).create({"local_code": "11111111"})
        with self.assertRaises(AccessError):
            self.env["pan.intrastat.threshold"].with_user(bookkeeper).search([])[
                :1
            ].amount = 1

        reader = self._user("group_account_readonly")
        self.assertEqual(declaration.with_user(reader).total_amount, 200)
        self.assertFalse(declaration.with_user(reader).pan_changed)
        year = self.env["pan.intrastat.year"].with_user(reader).create({"year": 2026})
        self.assertEqual(sum(year.line_ids.mapped("dispatches")), 200)
        with self.assertRaises(AccessError):
            declaration.with_user(reader).back2draft()
        manager = self._user("group_account_manager")
        self.env["pan.intrastat.threshold"].with_user(manager).search([])[:1].amount = 1

        clerk = self._user("group_account_invoice")
        with self.assertRaises(AccessError):
            declaration.with_user(clerk).read(["total_amount"])
        invoice = self._invoice(
            "out_invoice", self.german, [(self.lamp, 1, 50)], post=False
        )
        invoice.with_user(clerk).pan_intrastat_skip = True
        invoice.with_user(clerk).action_post()

    def test_companies(self):
        other = self.setup_other_company()["company"]
        other.country_id = self.env.ref("base.nl")
        self._invoice("out_invoice", self.german, [(self.lamp, 4, 50)])
        theirs = self._declaration(company_id=other.id)
        self.assertFalse(theirs.computation_line_ids)
        stranger = self._user("group_account_user")
        Declaration = self.env["intrastat.product.declaration"].with_user(stranger)
        self.assertFalse(Declaration.search([("id", "=", theirs.id)]))
        with self.assertRaises(AccessError):
            theirs.with_user(stranger).pan_check_ids.read(["message"])
            theirs.with_user(stranger).read(["state"])

    def test_branch(self):
        """A branch without a VAT number of its own declares with the head office"""
        self.company.child_ids = [Command.create({"name": "Branch"})]
        branch = self.company.child_ids
        self.cr.precommit.run()
        self.assertEqual(branch._pan_intrastat_company(), self.company)
        self.env.user.company_ids |= branch
        journal = self.company_data["default_journal_sale"]
        self._invoice("out_invoice", self.german, [(self.lamp, 4, 50)])
        self._invoice(
            "out_invoice",
            self.german,
            [(self.lamp, 1, 30)],
            company_id=branch.id,
            journal_id=journal.id,
        )
        declaration = self._declaration()
        found = declaration.computation_line_ids
        self.assertEqual(sum(found.mapped("amount_company_currency")), 230)
        half = self._user("group_account_user")
        with self.assertRaisesRegex(UserError, "Branch"):
            declaration.with_user(half).action_gather()
        branch.vat = "NL123456782B90"
        self.assertEqual(branch._pan_intrastat_company(), branch)
        declaration.action_gather()
        found = declaration.computation_line_ids
        self.assertEqual(sum(found.mapped("amount_company_currency")), 200)

    def test_running_total_of_another_company(self):
        self._invoice("out_invoice", self.german, [(self.lamp, 4, 50)])
        other = self.setup_other_company()["company"]
        Year = self.env["pan.intrastat.year"].with_user(
            self._user("group_account_user", other)
        )
        vals = {"company_id": self.company.id, "year": 2026}
        with self.assertRaises(AccessError):
            Year.create(vals)
        with self.assertRaises(AccessError):
            Year.onchange(
                vals, ["company_id"], {"line_ids": {"fields": {"dispatches": {}}}}
            )
