# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

import base64
from datetime import timedelta
from decimal import Decimal

from lxml import etree

from odoo import Command, fields
from odoo.tests import new_test_user

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

OURS = "NL91ABNA0417164300"
IBANS = [
    "NL20INGB0001234567",
    "DE89370400440532013000",
    "BE68539007547034",
    "FR1420041010050500013M02606",
]
# The example of De Nederlandsche Bank and the Bundesbank's
CREDITOR, OTHER_CREDITOR = "NL79ZZZ999999990000", "DE98ZZZ09999999999"


class DirectDebitCommon(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        cls.eur = cls.env.ref("base.EUR")
        cls.eur.active = True
        cls.company.currency_id = cls.eur
        cls.company.sepa_creditor_identifier = CREDITOR
        cls.bank = cls.company_data["default_journal_bank"]
        cls.bank.bank_account_id = cls.account(cls.company.partner_id, OURS)
        cls.method = cls.direct_debit(cls.bank)
        cls.customers = cls.env["res.partner"].create(
            [{"name": f"Customer {i}"} for i in range(4)]
        )
        for customer, iban in zip(cls.customers, IBANS, strict=True):
            cls.account(customer, iban)
            customer.property_inbound_payment_method_line_id = cls.method
        cls.company._pan_set_follow_up()
        cls.today = fields.Date.context_today(cls.company)
        cls.bookkeeper = cls.make_user("dd_bookkeeper", "account.group_account_user")

    @classmethod
    def make_user(cls, login, group, companies=None):
        companies = companies or cls.company
        return new_test_user(
            cls.env,
            login=login,
            groups=f"base.group_user,{group}",
            company_id=companies[0].id,
            company_ids=[Command.set(companies.ids)],
        )

    @classmethod
    def account(cls, partner, iban, **vals):
        return cls.env["res.partner.bank"].create(
            {"acc_number": iban, "partner_id": partner.id, **vals}
        )

    @classmethod
    def direct_debit(cls, journal):
        return journal.inbound_payment_method_line_ids.filtered(
            lambda line: line.code == "sepa_direct_debit"
        )

    @classmethod
    def mandate(cls, customer=None, validate=True, **vals):
        customer = customer or cls.customers[0]
        mandate = cls.env["account.banking.mandate"].create(
            {
                "partner_id": customer.id,
                "partner_bank_id": customer.bank_ids[:1].id,
                "company_id": cls.company.id,
                "signature_date": cls.today - timedelta(days=30),
                **vals,
            }
        )
        if validate:
            mandate.validate()
        return mandate

    # The work of a month -------------------------------------------------------

    def invoice(self, amount, customer=None, days=0, move_type="out_invoice", **vals):
        """Sent 20 days ago, so that the notice to the customer has passed"""
        move = self.env["account.move"].create(
            {
                "move_type": move_type,
                "partner_id": (customer or self.customers[0]).id,
                "invoice_date": self.today - timedelta(days=20),
                "invoice_payment_term_id": False,
                "invoice_date_due": self.today + timedelta(days=days),
                "invoice_line_ids": [
                    Command.create({"name": "A", "price_unit": amount, "tax_ids": []})
                ],
                **vals,
            }
        )
        move.action_post()
        return move

    def order(self, moves):
        return self.env["account.payment.order"].browse(
            moves.create_account_payment_line()["res_id"]
        )

    def collect(self, moves):
        """To the bank and back"""
        order = self.order(moves)
        order.draft2open()
        order.open2generated()
        order.generated2uploaded()
        return order

    def xml(self, order):
        return etree.fromstring(base64.b64decode(order.payment_file_id.datas))

    def bank_line(self, amount, text="/", day=None, **vals):
        return (
            self.env["account.bank.statement.line"]
            .with_context(_test_account_reconcile_oca=True)
            .create(
                {
                    "journal_id": self.bank.id,
                    "date": day or self.today,
                    "payment_ref": text,
                    "amount": amount,
                    **vals,
                }
            )
        )

    def reminded(self):
        run = self.env["credit.control.run"].create({"date": self.today})
        run.generate_credit_lines()
        moves = run.line_ids.move_line_id.move_id
        run.line_ids.unlink()
        run.unlink()
        return moves

    def balance(self, account, **where):
        """Straight from the table, posted entries only"""
        self.env.flush_all()
        self.env.cr.execute(
            "SELECT COALESCE(SUM(balance), 0) FROM account_move_line "
            "WHERE account_id = %s AND parent_state = 'posted' AND company_id = %s",
            [account.id, (where.get("company") or self.company).id],
        )
        return Decimal(str(self.env.cr.fetchone()[0])).quantize(Decimal("0.01"))
