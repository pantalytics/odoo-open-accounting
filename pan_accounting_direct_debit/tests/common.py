# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from datetime import timedelta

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
