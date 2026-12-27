# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from unittest.mock import patch

from lxml import etree, html

from odoo import Command
from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, tagged
from odoo.tools import mute_logger

from odoo.addons.account.tests.common import AccountTestInvoicingCommon


@tagged("post_install", "-at_install")
class TestStatement(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.customer = cls.env["res.partner"].create(
            {"name": "Sample Shop", "is_company": True, "email": "shop@example.com"}
        )
        cls.person = cls.env["res.partner"].create(
            {"name": "Someone", "parent_id": cls.customer.id}
        )
        cls.silent = cls.env["res.partner"].create({"name": "No Mail", "email": False})
        cls.nothing = cls.env["res.partner"].create({"name": "Nothing Open"})
        cls.receivable = cls.company_data["default_account_receivable"]
        cls.invoice(cls.customer, 100, "2025-01-10")
        cls.paid = cls.invoice(cls.customer, 60, "2025-02-10")
        cls.env["account.payment.register"].with_context(
            active_model="account.move", active_ids=cls.paid.ids
        ).create({"amount": 25, "payment_date": "2025-03-01"})._create_payments()
        cls.invoice(cls.customer, 7, "2025-06-10")
        cls.invoice(cls.silent, 30, "2025-01-10")

    @classmethod
    def invoice(cls, partner, amount, day, company=None, currency=None):
        env = cls.env["account.move"].with_company(company or cls.env.company)
        move = env.create(
            {
                "move_type": "out_invoice",
                "partner_id": partner.id,
                "invoice_date": day,
                "date": day,
                "invoice_date_due": day,
                **({"currency_id": currency.id} if currency else {}),
                "invoice_line_ids": [
                    Command.create(
                        {
                            "name": "Line",
                            "price_unit": amount,
                            "tax_ids": [Command.clear()],
                            "account_id": cls.company_data[
                                "default_account_revenue"
                            ].id,
                        }
                    )
                ],
            }
        )
        move.action_post()
        return move

    def wizard(self, partners=None, name="outstanding", **vals):
        partners = partners if partners is not None else self.customer
        return (
            self.env[f"{name}.statement.wizard"]
            .with_context(active_model="res.partner", active_ids=partners.ids)
            .create({"date_end": "2025-04-30", **vals})
        )

    def values(self, wizard):
        data = wizard._prepare_statement()
        report = f"report.partner_statement.{wizard._name.split('.')[0]}_statement"
        return self.env[report]._get_report_values(data["partner_ids"], data)

    def balance(self, partner, day, companies=None):
        """In the books, without looking at what is matched"""
        self.env.flush_all()
        self.env.cr.execute(
            """SELECT COALESCE(SUM(l.debit - l.credit), 0) FROM account_move_line l
                 JOIN account_move m ON m.id = l.move_id
                WHERE m.state = 'posted' AND l.partner_id = %s AND l.account_id = %s
                  AND l.date <= %s AND l.company_id IN %s""",
            [
                partner.id,
                self.receivable.id,
                day,
                tuple((companies or self.company).ids),
            ],
        )
        return float(self.env.cr.fetchone()[0])

    def due(self, values, partner):
        currencies = values["data"][partner.id]["currencies"]
        return {
            values["Currencies"][key].name: round(currency["amount_due"], 2)
            for key, currency in currencies.items()
        }

    def test_open_items(self):
        values = self.values(self.wizard())
        self.assertEqual(self.balance(self.customer, "2025-04-30"), 135)
        self.assertEqual(
            self.due(values, self.customer), {self.company.currency_id.name: 135}
        )

    def test_activity(self):
        values = self.values(self.wizard(name="activity", date_start="2025-02-01"))
        self.assertEqual(
            self.due(values, self.customer), {self.company.currency_id.name: 135}
        )

    def test_language_of_the_contact(self):
        """A Dutch customer of somebody who works in English"""
        self.env["res.lang"]._activate_lang("nl_NL")
        self.env["ir.module.module"].search(
            [
                (
                    "name",
                    "in",
                    ("partner_statement", "pan_accounting_partner_statement"),
                )
            ]
        )._update_translations(["nl_NL"], overwrite=True)
        self.customer.lang = "nl_NL"
        self.env.flush_all()
        for name, title in (
            ("outstanding", "Overzicht tot en met 30-04-2025, in "),
            ("activity", "Overzicht van 01-02-2025 tot en met 30-04-2025, in "),
        ):
            more = {"date_start": "2025-02-01"} if name == "activity" else {}
            data = self.wizard(
                self.customer, name=name, show_aging_buckets=True, **more
            )._prepare_statement()
            page = (
                self.env["ir.actions.report"]
                .with_context(lang="en_US")
                ._render_qweb_html(
                    f"partner_statement.{name}_statement", data["partner_ids"], data
                )[0]
                .decode()
            )
            for word in (
                title,
                "Omschrijving",
                "saldo" if name == "activity" else "Saldo",
                "1 - 30 dagen",
                "Naam:",
            ):
                self.assertIn(word, page)
            for word in ("Due Date", "Days", "Statement of Account", "Aging"):
                self.assertNotIn(word, page)
            if name == "activity":
                self.assertIn("Betaling", page)

    def test_contact_person(self):
        """The invoices are on the company"""
        wizard = self.wizard(self.person)
        self.assertEqual(wizard.partner_ids, self.customer)
        self.assertEqual(
            self.due(self.values(wizard), self.customer),
            {self.company.currency_id.name: 135},
        )

    def test_everybody(self):
        found = self.wizard(self.env["res.partner"])._pan_partners()
        self.assertIn(self.customer, found)
        self.assertIn(self.silent, found)
        self.assertNotIn(self.nothing, found)
        # Paid later: open on that day
        self.env["account.payment.register"].with_context(
            active_model="account.move",
            active_ids=self.env["account.move"]
            .search([("partner_id", "=", self.silent.id)])
            .ids,
        ).create({"payment_date": "2025-08-01"})._create_payments()
        found = self.wizard(self.env["res.partner"])._pan_partners()
        self.assertIn(self.silent, found)
        found = self.wizard(self.env["res.partner"], date_end="2025-08-31")
        self.assertNotIn(self.silent, found._pan_partners())

    def test_other_currency(self):
        currency = self.setup_other_currency("GBP", rates=[("2025-01-01", 2.0)])
        self.invoice(self.customer, 50, "2025-03-10", currency=currency)
        self.assertEqual(
            self.due(self.values(self.wizard()), self.customer),
            {self.company.currency_id.name: 135, "GBP": 50},
        )

    def test_branch(self):
        branch = self.env["res.company"].create(
            {"name": "Branch", "parent_id": self.company.id}
        )
        self.env.user.company_ids += branch
        self.customer.with_company(
            branch
        ).property_account_receivable_id = self.receivable
        self.invoice(self.customer, 11, "2025-03-10", branch)
        both = self.company + branch
        self.assertEqual(self.balance(self.customer, "2025-04-30", both), 146)
        name = self.company.currency_id.name
        for kind, more in (
            ("outstanding", {}),
            ("activity", {"date_start": "2025-02-01"}),
        ):
            values = self.values(self.wizard(name=kind, **more))
            self.assertEqual(self.due(values, self.customer), {name: 146})
            [buckets] = [
                c["buckets"]
                for c in values["data"][self.customer.id]["currencies"].values()
            ]
            self.assertAlmostEqual(buckets["balance"], 146)
        values = self.values(self.wizard(company_id=branch.id))
        self.assertEqual(self.due(values, self.customer), {name: 11})

    # --- Email ----------------------------------------------------------------------------

    def fake_pdf(self):
        return self.startPatcher(
            patch.object(
                type(self.env["ir.actions.report"]),
                "_render_qweb_pdf",
                autospec=True,
                return_value=(b"%PDF-1.4 fake", "pdf"),
            )
        )

    def test_send_one(self):
        self.fake_pdf()
        action = self.wizard().action_send()
        self.assertEqual(action["res_model"], "mail.compose.message")
        composer = (
            self.env["mail.compose.message"]
            .with_context(**action["context"])
            .create({})
        )
        self.assertEqual(composer.partner_ids, self.customer)
        self.assertEqual(composer.attachment_ids.mimetype, "application/pdf")
        self.assertIn(self.company.name, composer.subject)
        self.assertIn("2025", composer.body)

    def test_send_many(self):
        render = self.fake_pdf()
        wizard = self.wizard(self.customer + self.silent + self.nothing)
        before = self.customer.message_ids
        with mute_logger("odoo.addons.mail.models.mail_mail"):
            action = wizard.action_send()
        self.assertIn("Statements sent: 1", action["params"]["message"])
        self.assertIn("No Mail", action["params"]["message"])
        message = self.customer.message_ids - before
        self.assertEqual(len(message), 1)
        self.assertEqual(message.partner_ids, self.customer)
        self.assertEqual(len(message.attachment_ids), 1)
        # A PDF for one contact has only that contact in it
        self.assertEqual(
            [call.kwargs["data"]["partner_ids"] for call in render.call_args_list],
            [self.customer.ids],
        )
        self.assertFalse(self.silent.message_ids.attachment_ids)
        with self.assertRaises(UserError):
            wizard.action_send()

    def test_who_may_send(self):
        """Who invoices, also without the right to change contacts"""
        self.fake_pdf()
        for name, group in (
            ("send_invoicing", "account.group_account_invoice"),
            ("send_keeper", "account.group_account_user"),
        ):
            user = self.make_user(name, group)
            user.group_ids += self.env.ref("base.group_user")
            user.email = f"{name}@example.com"
            self.assertFalse(self.customer.with_user(user).has_access("write"))
            wizard = self.wizard(self.customer + self.silent)
            before = self.customer.message_ids
            ask = wizard.with_user(user).action_ask_send()
            ask = self.env[ask["res_model"]].with_user(user).browse(ask["res_id"])
            self.assertEqual(ask.customer_count, 1)
            self.assertEqual(ask.without_email, "No Mail")
            with mute_logger("odoo.addons.mail.models.mail_mail"):
                ask.action_send()
            message = self.customer.message_ids - before
            self.assertEqual(message.author_id, user.partner_id)
            self.assertEqual(message.attachment_ids.res_model, "res.partner")
            self.assertEqual(message.attachment_ids.res_id, self.customer.id)
            # One contact: through the window of the email
            before = self.customer.message_ids
            action = self.wizard().with_user(user).action_send()
            composer = (
                self.env["mail.compose.message"]
                .with_user(user)
                .with_context(**action["context"])
                .create({})
            )
            with mute_logger("odoo.addons.mail.models.mail_mail"):
                composer.action_send_mail()
            message = self.customer.message_ids - before
            self.assertEqual(message.attachment_ids.res_id, self.customer.id)
            # Only for a statement
            with (
                self.assertRaises(AccessError),
                mute_logger("odoo.addons.base.models.ir_rule"),
            ):
                self.nothing.with_user(user).message_post(body="Hello")
        reader = self.make_user("send_reader", "account.group_account_readonly")
        for step in ("action_send", "action_ask_send"):
            with self.assertRaises(AccessError):
                getattr(self.wizard().with_user(reader), step)()

    def test_the_buttons_of_each_role(self):
        for model in ("outstanding", "activity", "detailed.activity"):
            for group, send, view in (
                ("account.group_account_invoice", 2, "btn-secondary"),
                ("account.group_account_readonly", 0, "btn-primary"),
            ):
                login = f"b_{model}_{group[-8:]}"
                arch = etree.fromstring(
                    self.env[f"{model}.statement.wizard"]
                    .with_user(self.make_user(login, group))
                    .get_view(view_type="form")["arch"]
                )
                self.assertEqual(len(arch.xpath("//button[@string='Send']")), send)
                [button] = arch.xpath("//button[@name='button_export_html']")
                self.assertEqual(button.get("class", "btn-secondary"), view)

    def test_nothing_to_send(self):
        self.fake_pdf()
        with self.assertRaises(UserError):
            self.wizard(self.nothing).action_send()
        with self.assertRaises(UserError):
            self.wizard(account_type="liability_payable").action_send()

    # --- Rights ---------------------------------------------------------------------------

    def make_user(self, name, group):
        return self.env["res.users"].create(
            {
                "name": name,
                "login": f"pan_{name}",
                "group_ids": [Command.set(self.env.ref(group).ids)],
                "company_id": self.company.id,
                "company_ids": [Command.set(self.company.ids)],
            }
        )

    def test_rights(self):
        data = self.wizard()._prepare_statement()
        report = self.env["report.partner_statement.outstanding_statement"]
        for name, group in (
            ("invoicing", "account.group_account_invoice"),
            ("reader", "account.group_account_readonly"),
        ):
            user = self.make_user(name, group)
            self.assertTrue(
                user.has_group("partner_statement.group_outstanding_statement")
            )
            self.assertTrue(
                report.with_user(user)._get_report_values([], dict(data))["doc_ids"]
            )
            self.env["outstanding.statement.wizard"].with_user(user).create({})
        with self.assertRaises(AccessError):
            report.with_user(
                self.make_user("plain", "base.group_user")
            )._get_report_values([], dict(data))
        other = self.setup_other_company()["company"]
        with self.assertRaises(AccessError):
            report.with_user(user)._get_report_values(
                [], {**data, "company_id": other.id}
            )

    # --- Ledger ---------------------------------------------------------------------------

    def test_partner_ledger(self):
        # OCA's dialog wants exactly one account for the undistributed result
        self.company.get_unaffected_earnings_account()
        action = self.person.action_pan_ledger()
        wizard = Form(
            self.env[action["res_model"]].with_context(**action["context"]),
            view=action["view_id"][0],
        )
        wizard = wizard.save()
        wizard.write({"date_from": "2025-02-01", "date_to": "2025-04-30"})
        self.assertEqual(wizard.partner_ids, self.customer)
        self.assertEqual(wizard.grouped_by, "partners")
        self.assertIn(self.receivable, wizard.account_ids)
        data = {
            **wizard._prepare_report_data(),
            **wizard._prepare_report_general_ledger(),
        }
        values = self.env[
            "report.account_financial_report.general_ledger"
        ]._get_report_values(wizard.ids, data)
        [account] = [
            row for row in values["general_ledger"] if row["id"] == self.receivable.id
        ]
        [partner] = [r for r in account["list_grouped"] if r["id"] == self.customer.id]
        # Its own name, and the general ledger keeps that of OCA
        Xlsx = self.env["report.a_f_r.report_general_ledger_xlsx"]
        for grouped, title in (
            ("partners", "Partner Ledger"),
            ("none", "General Ledger"),
        ):
            wizard.grouped_by = grouped
            shown = wizard.button_export_html()
            self.assertEqual(shown["name"], title)
            content = self.env["ir.actions.report"]._render_qweb_html(
                "account_financial_report.general_ledger",
                wizard.ids,
                dict(shown["params"]["data"]),
            )[0]
            [heading] = html.fromstring(content).xpath("//h4")
            self.assertEqual(heading.text_content().split(" -")[0].strip(), title)
            name = Xlsx._get_report_name(wizard, data=shown["params"]["data"])
            self.assertTrue(name.startswith(title))
        self.assertEqual(partner["init_bal"]["balance"], 100)
        self.assertEqual(partner["fin_bal"]["balance"], 135)

    def test_screens(self):
        for name in ("outstanding", "activity", "detailed.activity"):
            view = self.env[f"{name}.statement.wizard"].get_view(view_type="form")
            tree = html.fromstring(view["arch"])
            self.assertFalse(tree.xpath("//div[@name='info']"))
            self.assertTrue(tree.xpath("//*[@name='action_send']"))
        for name in ("outstanding", "activity", "detailed_activity"):
            action = self.env.ref(f"partner_statement.{name}_statement_wizard_action")
            self.assertFalse(action.binding_model_id)
