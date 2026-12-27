# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""Three companies, one return. The amounts are counted by hand or by SQL."""

from datetime import date

from freezegun import freeze_time

from odoo import Command
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tests import new_test_user, tagged

from odoo.addons.pan_l10n_nl_books.tests.common import DutchBooksCommon

Q1 = (date(2026, 1, 1), date(2026, 3, 31))
Q2 = (date(2026, 4, 1), date(2026, 6, 30))


@tagged("post_install", "-at_install")
@freeze_time("2026-07-10")
class TestVatGroup(DutchBooksCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.main = cls.company
        cls.works, cls.shop = (
            cls._create_company(
                name=name, vat=vat, country_id=cls.env.ref("base.nl").id
            )
            for name, vat in (("Works", "NL123456782B90"), ("Shop", "NL000000012B14"))
        )
        cls.env.user.company_ids |= cls.works | cls.shop
        cls.group = cls.env["pan.l10n.nl.vat.group"].create(
            {
                "name": "Holding group",
                "vat": "123456789B01",
                "company_id": cls.main.id,
                "member_ids": [
                    Command.create(
                        {"company_id": cls.works.id, "date_from": date(2025, 1, 1)}
                    )
                ],
            }
        )

    def ref(self, name, company):
        return self.env["account.chart.template"].with_company(company).ref(name)

    def sell(self, company, partner, amount, tax=None, day=date(2026, 2, 10), **vals):
        """Without a tax: as Odoo fills it in from the product"""
        kind = vals.pop("kind", "out_invoice")
        use = "supplier_taxes_id" if kind.startswith("in") else "taxes_id"
        default = "btw_21_buy" if kind.startswith("in") else "btw_21"
        product = self.env["product.product"].create(
            {"name": "Hours", use: [Command.set(self.ref(default, company).ids)]}
        )
        line = {"product_id": product.id, "price_unit": amount}
        if tax:
            line["tax_ids"] = [Command.set(self.ref(tax, company).ids)]
        move = (
            self.env["account.move"]
            .with_company(company)
            .create(
                {
                    "move_type": kind,
                    "company_id": company.id,
                    "partner_id": partner.id,
                    "invoice_date": day,
                    "date": day,
                    "invoice_line_ids": [Command.create(line)],
                }
            )
        )
        move.action_post()
        return move

    def make_return(self, period=Q1, company=None):
        company = company or self.main
        statement = (
            self.env["l10n.nl.vat.statement"]
            .with_context(allowed_company_ids=company.ids)
            .create({"from_date": period[0], "to_date": period[1]})
        )
        statement.statement_update()
        self.env.flush_all()
        self.env.invalidate_all()
        return statement

    def box(self, statement, code):
        line = statement.line_ids.filtered(lambda ln: ln.code == code)
        return (line.omzet, line.btw)

    # --- One return ------------------------------------------------------------------

    def test_all_members_with_one_selected(self):
        self.sell(self.main, self.customer_nl, 1000)
        self.sell(self.works, self.customer_nl, 300)
        self.sell(self.shop, self.customer_nl, 5000)
        statement = self.make_return()
        self.assertEqual(statement.pan_vat_group_id, self.group)
        self.assertEqual(self.box(statement, "1a"), (1300, 273))
        self.assertTrue(statement.pan_ready, statement.pan_check_messages)
        statement.post()
        self.env.invalidate_all()
        self.env.cr.execute(
            """SELECT company_id, COUNT(*) FROM account_move
                WHERE l10n_nl_vat_statement_id = %s GROUP BY 1 ORDER BY 1""",
            [statement.id],
        )
        self.assertEqual(
            self.env.cr.fetchall(), [(self.main.id, 1), (self.works.id, 1)]
        )
        statement.reset()
        self.env.flush_all()
        self.env.cr.execute(
            "SELECT COUNT(*) FROM account_move WHERE l10n_nl_vat_statement_id = %s",
            [statement.id],
        )
        self.assertEqual(self.env.cr.fetchone(), (0,))
        # The shop is no member, so it has its own
        self.assertEqual(self.box(self.make_return(company=self.shop), "1a")[1], 1050)

    def test_the_screen_with_one_company(self):
        """What the form reads, with only the main company selected"""
        self.sell(self.works, self.customer_nl, 300)
        self.sell(self.works, self.customer_nl, 70, day=date(2025, 12, 1))
        statement = self.make_return()
        user = new_test_user(
            self.env,
            "main.selected",
            "account.group_account_manager,base.group_multi_company",
            company_id=self.main.id,
            company_ids=[Command.set((self.main | self.works).ids)],
        )
        for state in ("draft", "posted"):
            read = (
                statement.with_user(user)
                .with_context(allowed_company_ids=self.main.ids)
                .web_read(
                    {
                        "pan_check_messages": {},
                        "unreported_move_ids": {"fields": {"name": {}}},
                        "move_line_ids": {"fields": {"name": {}}},
                        "fiscal_unit_company_ids": {"fields": {"display_name": {}}},
                        "pan_icp_line_ids": {"fields": {"company_vat": {}}},
                    }
                )[0]
            )
            self.assertFalse(read["unreported_move_ids"], state)
            self.assertFalse(read["move_line_ids"], state)
            if state == "draft":
                statement.post()
            self.env.flush_all()
            self.env.invalidate_all()

    def test_no_access_to_a_member(self):
        self.sell(self.works, self.customer_nl, 300)
        user = new_test_user(
            self.env,
            "main.only",
            "account.group_account_user",
            company_id=self.main.id,
            company_ids=[Command.set(self.main.ids)],
        )
        statement = self.make_return().with_user(user)
        self.assertIn("Works", statement.pan_check_messages)
        for action in ("statement_update", "post", "pan_icp_update"):
            with self.assertRaisesRegex(UserError, "Works"):
                getattr(statement, action)()
        with self.assertRaises(AccessError):
            self.group.with_user(user).name = "x"
        # And who has only the member sees neither the group nor its return
        other = new_test_user(
            self.env,
            "works.only",
            "account.group_account_manager",
            company_id=self.works.id,
            company_ids=[Command.set(self.works.ids)],
        )
        self.assertFalse(self.group.with_user(other).search([]))
        returns = self.env["l10n.nl.vat.statement"].with_user(other)
        self.assertFalse(
            returns.with_context(allowed_company_ids=self.works.ids).search([])
        )
        # But invoices within the group go right
        partner = self.main.partner_id.with_user(other).with_company(self.works)
        position = self.env["account.fiscal.position"].with_user(other)
        position = position.with_company(self.works)._get_fiscal_position(partner)
        self.assertTrue(position.pan_vat_group)

    def test_only_your_own_companies(self):
        """Who puts a company in a group empties its return"""
        self.sell(self.main, self.customer_nl, 1000)
        admin = new_test_user(
            self.env,
            "shop.admin",
            "account.group_account_manager,base.group_system",
            company_id=self.shop.id,
            company_ids=[Command.set(self.shop.ids)],
        )
        Group = self.env["pan.l10n.nl.vat.group"].with_user(admin)
        Member = self.env["pan.l10n.nl.vat.group.member"].with_user(admin)
        day = date(2026, 1, 1)
        vals = {"name": "Mine", "vat": "000000012B01", "company_id": self.shop.id}
        taken = {"company_id": self.main.id, "date_from": day}
        free = self._create_company(name="Free", country_id=self.env.ref("base.nl").id)
        with self.assertRaises(AccessError):
            Group.create(
                {
                    **vals,
                    "member_ids": [
                        Command.create({"company_id": free.id, "date_from": day})
                    ],
                }
            )
        with self.assertRaises(AccessError):
            Group.create({**vals, "company_id": self.main.id})
        mine = Group.create(vals)
        theirs = self.group.member_ids.with_user(admin)
        for wrong in (
            lambda: Member.create({**taken, "group_id": mine.id}),
            lambda: mine.write({"member_ids": [Command.create(taken)]}),
            lambda: mine.write({"company_id": self.works.id}),
            lambda: theirs.write({"group_id": mine.id}),
            lambda: theirs.unlink(),
            lambda: Member.create(
                {
                    "group_id": self.group.id,
                    "company_id": self.shop.id,
                    "date_from": day,
                }
            ),
        ):
            with self.assertRaises(AccessError), self.cr.savepoint():
                wrong()
            self.env.invalidate_all()
        self.assertFalse(mine.member_ids)
        self.assertEqual(self.group.member_ids.company_id, self.works)
        shown = Member.onchange(
            {**taken, "group_id": mine.id}, ["company_id"], {"vat": {}}
        )
        self.assertFalse(shown["value"].get("vat"))
        self.assertEqual(self.box(self.make_return(), "1a"), (1000, 210))

    def test_a_running_quarter(self):
        with self.assertRaisesRegex(UserError, "can be closed after"):
            self.make_return((date(2026, 7, 1), date(2026, 9, 30))).post()

    def test_icp_per_member(self):
        """Toelichting ICP 2026, page 8: each company of the unit files its own"""
        self.sell(self.main, self.customer_de, 500, "btw_X0_producten")
        self.sell(self.works, self.customer_de, 200, "btw_X0_producten")
        self.sell(self.works, self.customer_be, 90, "btw_X0_diensten")
        statement = self.make_return()
        self.assertEqual(self.box(statement, "3b")[0], 790)
        self.assertTrue(statement.pan_ready, statement.pan_check_messages)
        self.assertEqual(
            sorted(
                (line.company_vat, line.vat, line.amount_goods, line.amount_services)
                for line in statement.pan_icp_line_ids
            ),
            [
                (self.main.vat, "DE123456788", 500, 0),
                (self.works.vat, "BE0477472701", 0, 90),
                (self.works.vat, "DE123456788", 200, 0),
            ],
        )
        self.works.vat = False
        statement.invalidate_recordset()
        self.assertIn("Works has no VAT number", statement.pan_check_messages)

    # --- Between members -------------------------------------------------------------

    def test_no_vat_between_members(self):
        sale = self.sell(self.main, self.works.partner_id, 800)
        self.assertEqual((sale.amount_tax, sale.amount_total), (0, 800))
        self.assertTrue(sale.fiscal_position_id.pan_vat_group)
        bill = self.sell(self.works, self.main.partner_id, 800, kind="in_invoice")
        self.assertEqual(bill.amount_tax, 0)
        self.assertEqual(self.sell(self.main, self.shop.partner_id, 100).amount_tax, 21)
        # A tax that was made after the group
        tax = self.ref("btw_21", self.main).copy({"name": "21% new"})
        self.assertEqual(sale.fiscal_position_id.map_tax(tax).amount, 0)
        statement = self.make_return()
        self.assertEqual(self.box(statement, "1a"), (100, 21))
        self.assertEqual(statement.btw_total, 21)
        self.assertTrue(statement.pan_ready, statement.pan_check_messages)

    def test_vat_between_members_is_named(self):
        wrong = self.sell(self.main, self.works.partner_id, 800, "btw_21")
        statement = self.make_return()
        self.assertIn(
            f"VAT between members of the VAT group: {wrong.name}",
            statement.pan_check_messages,
        )

    def test_the_day_of_the_invoice_counts(self):
        self.group.member_ids.date_to = date(2026, 2, 14)
        partner = self.works.partner_id
        self.assertEqual(self.sell(self.main, partner, 100).amount_tax, 0)
        later = self.sell(self.main, partner, 100, day=date(2026, 2, 15))
        self.assertEqual(later.amount_tax, 21)
        waiting = self.sell(self.main, partner, 100, day=date(2026, 2, 13))
        waiting.button_draft()
        wrong = later.copy({"invoice_date": date(2026, 2, 20)})
        wrong.date = date(2026, 2, 20)
        zero = self.main._pan_vat_group_position().tax_ids
        wrong.invoice_line_ids.tax_ids = zero.filtered(
            lambda tax: tax.type_tax_use == "sale"
        )
        wrong.action_post()
        statement = self.make_return()
        self.assertIn(
            f"VAT group tax for a contact that was not in the group: {wrong.name}",
            statement.pan_check_messages,
        )

    def test_chosen_on_the_contact(self):
        own = self.env["account.fiscal.position"].create({"name": "Own choice"})
        self.works.partner_id.with_company(self.main).property_account_position_id = own
        sale = self.sell(self.main, self.works.partner_id, 800)
        self.assertEqual(sale.fiscal_position_id, own)

    # --- Joining and leaving ---------------------------------------------------------

    def test_joins_and_leaves_on_the_way(self):
        """Every entry is on one return, whatever is made first"""
        self.group.member_ids = [
            Command.create({"company_id": self.shop.id, "date_from": date(2026, 2, 15)})
        ]
        self.group.member_ids.filtered(
            lambda member: member.company_id == self.works
        ).date_to = date(2026, 3, 10)
        for company in (self.works, self.shop):
            for day in (date(2026, 2, 14), date(2026, 2, 15)):
                self.sell(company, self.customer_nl, 100, day=day)
            for day in (date(2026, 3, 10), date(2026, 3, 11)):
                self.sell(company, self.customer_nl, 1000, day=day)
        own = {
            company: self.box(self.make_return(company=company), "1a")[0]
            for company in (self.works, self.shop)
        }
        self.assertEqual(own, {self.works: 1000, self.shop: 100})
        statement = self.make_return()
        self.assertEqual(self.box(statement, "1a")[0], 1200 + 2100)
        self.assertEqual(statement._pan_last_day(self.works), date(2026, 3, 10))
        self.assertEqual(statement._pan_last_day(self.shop), date(2026, 3, 31))
        # In the next quarter one is gone
        after = self.make_return(Q2)
        self.assertEqual(
            sorted(after._get_company_ids_full_list()),
            sorted((self.main | self.shop).ids),
        )

    def test_a_period_once(self):
        """Refused for who was in the group, not for who came or left on the way"""
        self.group.member_ids = [
            Command.create({"company_id": self.shop.id, "date_from": date(2026, 2, 15)})
        ]
        self.make_return().post()
        with self.assertRaisesRegex(UserError, "is posted for this period"):
            self.make_return(company=self.works).post()
        own = self.make_return(company=self.shop)
        own.post()
        self.assertEqual(own.state, "posted")

    def test_late_entry_of_who_left(self):
        self.group.member_ids.date_to = date(2026, 3, 31)
        self.make_return().post()
        self.assertEqual(
            self.make_return(Q2)._get_company_ids_full_list(), self.main.ids
        )
        self.works.tax_lock_date = False
        self.sell(self.works, self.customer_nl, 100)
        statement = self.env["l10n.nl.vat.statement"].search(
            [("from_date", "=", Q2[0])]
        )
        statement.statement_update()
        self.assertIn("are on no return", statement.pan_check_messages)
        statement.add_all_undeclared_invoices()
        statement.statement_update()
        self.assertEqual(self.box(statement, "1a"), (100, 21))

    def test_member_with_a_return(self):
        """In the group the whole period: the return of the group is above it"""
        self.sell(self.works, self.customer_nl, 100)
        statement = self.make_return()
        own = self.make_return(company=self.works)
        self.assertEqual(own.parent_id, statement)
        self.assertFalse(own.line_ids)
        statement.unlink()
        own.invalidate_recordset()
        own.statement_update()
        self.assertEqual(self.box(own, "1a"), (0, 0))
        self.assertIn("In VAT group Holding group", own.pan_check_messages)

    def test_a_posted_return_does_not_change(self):
        statement = self.make_return()
        statement.post()
        member = self.group.member_ids
        with self.assertRaisesRegex(UserError, "is posted"), self.cr.savepoint():
            member.date_to = date(2026, 2, 1)
        with self.assertRaisesRegex(UserError, "is posted"), self.cr.savepoint():
            member.unlink()
        with self.assertRaisesRegex(UserError, "is posted"), self.cr.savepoint():
            self.group.member_ids = [
                Command.create(
                    {"company_id": self.shop.id, "date_from": date(2026, 3, 1)}
                )
            ]
        with self.assertRaisesRegex(UserError, "is posted"), self.cr.savepoint():
            self.group.company_id = self.shop
        self.env.invalidate_all()
        member.date_to = date(2026, 6, 1)
        self.group.member_ids = [
            Command.create({"company_id": self.shop.id, "date_from": date(2026, 4, 1)})
        ]

    def test_number_of_the_return(self):
        for number in "NL123456789B01", "1234.56.789.B.02", "123456789b01", False:
            self.group.vat = number
        for number in "123", "123456789", "NL123456789B0", "BE0477472701":
            with (
                self.subTest(number=number),
                self.assertRaisesRegex(ValidationError, "123456789B01"),
                self.cr.savepoint(),
            ):
                self.group.vat = number

    def test_read_only_sees_the_group(self):
        """Only with its companies, and without a way to change it"""
        reader = new_test_user(
            self.env,
            "group.reader",
            "account.group_account_readonly",
            company_id=self.main.id,
            company_ids=[Command.set(self.main.ids)],
        )
        menu = self.env.ref("pan_l10n_nl_vat_group.menu_vat_group")
        env = self.env(user=reader, context={"allowed_company_ids": self.main.ids})
        self.assertIn(menu.id, env["ir.ui.menu"].load_web_menus(False))
        group = self.group.with_env(env)
        self.assertEqual(group.name, self.group.name)
        with self.assertRaises(AccessError):
            group.name = "Other"
        # Not next to a company that files elsewhere
        abroad = self.env["res.company"].create(
            {"name": "Abroad", "country_id": self.env.ref("base.us").id}
        )
        reader.sudo().company_ids |= abroad
        env = self.env(user=reader, context={"allowed_company_ids": abroad.ids})
        self.assertNotIn(menu.id, env["ir.ui.menu"].load_web_menus(False))

    def test_what_a_group_may_be(self):
        def join(company, start=date(2026, 1, 1), end=False):
            self.group.member_ids = [
                Command.create(
                    {"company_id": company.id, "date_from": start, "date_to": end}
                )
            ]

        abroad = self.env["res.company"].create(
            {"name": "Abroad", "country_id": self.env.ref("base.us").id}
        )
        for company in (self.works, self.main, abroad):
            with self.assertRaises(ValidationError), self.cr.savepoint():
                join(company)
        self.group.member_ids.date_to = date(2026, 1, 31)
        join(self.works, date(2026, 3, 1))
        with self.assertRaises(ValidationError), self.cr.savepoint():
            self.group.copy({"company_id": self.works.id})
        with self.assertRaises(ValidationError), self.cr.savepoint():
            self.group.copy()

    def test_branches_of_a_member(self):
        self.works.child_ids = [
            Command.create(
                {"name": "Works South", "country_id": self.env.ref("base.nl").id}
            )
        ]
        branch = self.works.child_ids
        self.env.user.company_ids |= branch
        self.cr.precommit.run()
        self.sell(branch, self.customer_de, 100, "btw_X0_producten")
        self.sell(self.works, self.customer_de, 10, "btw_X0_producten")
        statement = self.make_return()
        self.assertEqual(self.box(statement, "3b")[0], 110)
        self.assertEqual(statement.pan_icp_line_ids.company_id, self.works)
        self.assertEqual(self.sell(branch, self.main.partner_id, 100).amount_tax, 0)

    def test_without_a_group(self):
        """Nothing changes for the others, and for what was posted before"""
        self.group.active = False
        sale = self.sell(self.main, self.works.partner_id, 100)
        self.assertEqual(sale.amount_tax, 21)
        statement = self.make_return()
        self.assertFalse(statement.pan_vat_group_id)
        self.assertFalse(statement.multicompany_fiscal_unit)

    # --- With the closing entry ------------------------------------------------------

    def test_closing_entry(self):
        if "pan.tax.closing" not in self.env:
            self.skipTest("pan_l10n_nl_tax_closing is not installed")
        self.group.member_ids.date_to = date(2026, 3, 10)
        self.sell(self.main, self.customer_nl, 1000.10)
        self.sell(self.works, self.customer_nl, 333.33)
        self.sell(self.works, self.vendor_nl, 50, kind="in_invoice")
        self.sell(self.main, self.works.partner_id, 800)
        after = self.sell(self.works, self.customer_nl, 100, day=date(2026, 3, 11))
        statement = self.make_return()
        statement.post()
        self.env.flush_all()
        self.env.invalidate_all()
        # 210.02 + 70.00 down, less 10.50 up
        self.assertEqual(statement.pan_filing_total, 280 - 11)

        def balances(company, names):
            self.env.flush_all()
            accounts = [self.ref(name, company).id for name in names]
            self.env.cr.execute(
                """SELECT COALESCE(SUM(balance), 0) FROM account_move_line
                    WHERE parent_state = 'posted' AND company_id = %s
                      AND account_id IN %s""",
                [company.id, tuple(accounts)],
            )
            return float(self.env.cr.fetchone()[0])

        vat = [
            self.ref(name, company).repartition_line_ids.account_id
            for company in (self.main, self.works)
            for name in ("btw_21", "btw_21_buy")
        ]
        self.env.cr.execute(
            """SELECT company_id, SUM(balance) FROM account_move_line
                WHERE parent_state = 'posted' AND account_id IN %s
             GROUP BY 1 HAVING SUM(balance) <> 0""",
            [tuple(self.env["account.account"].union(*vat).ids)],
        )
        # Only what the member files itself
        self.assertEqual(
            [(row[0], float(row[1])) for row in self.env.cr.fetchall()],
            [(self.works.id, -21.0)],
        )
        self.assertEqual(balances(self.main, ["vat_tax_liabilities"]), -269)
        self.assertEqual(balances(self.works, ["vat_tax_liabilities"]), 0)
        self.env.cr.execute(
            """SELECT ml.company_id, SUM(ml.balance) FROM account_move_line ml
                 JOIN account_move m ON m.id = ml.move_id
                 JOIN pan_tax_closing c ON c.id = m.pan_tax_closing_id
                WHERE c.pan_nl_statement_id = %s AND ml.partner_id IN %s
             GROUP BY 1""",
            [statement.id, tuple((self.main | self.works).partner_id.ids)],
        )
        between = {row[0]: float(row[1]) for row in self.env.cr.fetchall()}
        self.assertEqual(between, {self.main.id: 59.5, self.works.id: -59.5})
        self.assertEqual(self.main.tax_lock_date, date(2026, 3, 31))
        self.assertEqual(self.works.tax_lock_date, date(2026, 3, 10))
        own = self.make_return(company=self.works)
        self.assertEqual(own.btw_total, after.amount_tax)
        own.post()
        self.assertEqual(balances(self.works, ["vat_tax_liabilities"]), -21)
        for entry in statement.pan_closing_ids.move_ids:
            with self.assertRaisesRegex(UserError, "Reset that"):
                entry._reverse_moves([{"date": date(2026, 4, 1)}], cancel=True)
        statement.reset()
        self.env.flush_all()
        self.assertEqual(balances(self.main, ["vat_tax_liabilities"]), 0)

    def test_branches_without_a_group(self):
        """A return outside the group has its branches, as without this module"""
        north = self.env["res.company"].create(
            {"name": "North", "parent_id": self.shop.id}
        )
        self.env.user.company_ids |= north
        self.cr.precommit.run()
        self.sell(self.shop, self.customer_nl, 1000)
        self.sell(north, self.customer_nl, 5000)
        statement = self.make_return(company=self.shop)
        self.assertEqual(self.box(statement, "1a"), (6000, 1260))
        # In the group: all of it on that return
        self.group.member_ids = [
            Command.create({"company_id": self.shop.id, "date_from": date(2026, 1, 1)})
        ]
        self.assertEqual(self.box(self.make_return(), "1a"), (6000, 1260))
        self.group.active = False
        statement = self.make_return(company=self.shop)
        self.assertEqual(statement.pan_branch_ids, north)
