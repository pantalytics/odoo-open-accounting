# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""A bank that lives in this file: it answers as Ponto and GoCardless write that they do.
Nothing here goes over the network."""

import json
from datetime import datetime, timedelta
from unittest.mock import patch

import requests
from freezegun import freeze_time

from odoo import fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, HttpCase, new_test_user, tagged
from odoo.tools import mute_logger

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

IBAN = "NL91ABNA0417164300"
OTHER = "NL20INGB0001234567"
SYNC = "odoo.addons.pan_accounting_bank_sync.models.online_bank_statement_provider"


class Answer:
    def __init__(self, data, status=200):
        self.status_code = status
        self.text = json.dumps(data)


class FakeBank:
    """Both services, with one list of transactions"""

    def __init__(self):
        self.client = ("client", "secret")
        self.accounts = {IBAN: "acc-1"}
        self.transactions = []
        self.requests = []
        self.status = 200
        self.down = False
        self.prefix = "tx"

    def add(self, day, amount, text, name="Customer", account=OTHER, time="10:00:00"):
        self.transactions.append(
            {
                "nr": len(self.transactions) + 1,
                "day": day,
                "time": time,
                "amount": amount,
                "text": text,
                "name": name,
                "account": account,
            }
        )

    def _id(self, item):
        return f"{self.prefix}-{item['nr']}"

    def request(self, method, url, params=None, data=None, headers=None, timeout=None):
        params = params or {}
        self.requests.append((method, url, dict(params)))
        if self.down:
            raise requests.ConnectionError("no route")
        if "myponto" in url:
            return self.ponto(url, params, headers)
        return self.gocardless(url, params, json.loads(data or "{}"))

    def get(self, url, **kwargs):
        return self.request("get", url, **kwargs)

    def post(self, url, **kwargs):
        return self.request("post", url, **kwargs)

    # As https://documentation.myponto.com writes it: newest first, `after` is a cursor
    def ponto(self, url, params, headers):
        if url.endswith("/oauth2/token"):
            import base64

            given = base64.b64decode(headers["Authorization"].split()[1]).decode()
            if given != ":".join(self.client):
                return Answer({"errors": [{"code": "invalidClient"}]}, 401)
            return Answer({"access_token": "token", "expires_in": 1799})
        if self.status != 200:
            return Answer({"errors": [{"code": "down"}]}, self.status)
        if url.endswith("/accounts"):
            return Answer(
                {
                    "data": [
                        {"id": key, "attributes": {"reference": iban}}
                        for iban, key in self.accounts.items()
                    ]
                }
            )
        newest = sorted(
            self.transactions, key=lambda t: (t["day"], t["nr"]), reverse=True
        )
        ids = [self._id(item) for item in newest]
        after = params.get("after")
        start = ids.index(after) + 1 if after else 0
        return Answer(
            {
                "data": [
                    {
                        "id": self._id(item),
                        "attributes": {
                            "executionDate": f"{item['day']}T{item['time']}.000Z",
                            "valueDate": f"{item['day']}T{item['time']}.000Z",
                            "amount": item["amount"],
                            "currency": "EUR",
                            "description": "Transfer",
                            "remittanceInformation": item["text"],
                            "counterpartName": item["name"],
                            "counterpartReference": item["account"],
                        },
                    }
                    for item in newest[start : start + params["limit"]]
                ]
            }
        )

    def gocardless(self, url, params, data):
        path = url.split("/api/v2/")[1].strip("/")
        if path == "token/new":
            if (data["secret_id"], data["secret_key"]) != self.client:
                return Answer({"detail": "Authentication failed"}, 401)
            return Answer(
                {
                    "access": "a",
                    "access_expires": 86400,
                    "refresh": "r",
                    "refresh_expires": 2592000,
                }
            )
        if self.status != 200:
            return Answer({"detail": "Rate limit exceeded"}, self.status)
        if path == "institutions":
            return Answer([{"id": "FAKE_NL", "name": "Fake", "countries": ["NL"]}])
        if path == "requisitions":
            self.reference = data["reference"]
            return Answer({"id": "req-1", "link": "https://fake.example/consent"}, 201)
        if path == "requisitions/req-1":
            ids = list(self.accounts.values())
            return Answer({"id": "req-1", "accounts": ids, "agreement": "agr-1"})
        if path == "agreements/enduser/agr-1":
            now = datetime.now().strftime("%Y-%m-%dT%H:%M:%S.%fZ")
            return Answer({"accepted": now, "access_valid_for_days": 90})
        for iban, key in self.accounts.items():
            if path == f"accounts/{key}":
                return Answer({"id": key, "iban": iban})
            if path == f"accounts/{key}/transactions":
                return Answer(
                    {
                        "transactions": {
                            "booked": [
                                {
                                    "transactionId": self._id(item),
                                    "bookingDate": item["day"],
                                    "transactionAmount": {
                                        "amount": str(item["amount"]),
                                        "currency": "EUR",
                                    },
                                    "remittanceInformationUnstructured": item["text"],
                                    "debtorName": item["name"],
                                    "debtorAccount": {"iban": item["account"]},
                                }
                                for item in self.transactions
                                if params["date_from"]
                                <= item["day"]
                                <= params["date_to"]
                            ]
                        }
                    }
                )
        return Answer({"detail": "Not found"}, 404)


class SyncCase(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.company_data["company"]
        cls.company.currency_id = cls.env.ref("base.EUR")
        cls.company.country_id = cls.env.ref("base.nl")
        cls.env.user.tz = "Europe/Amsterdam"
        cls.env.user.group_ids += cls.env.ref("account.group_account_manager")
        cls.journal = cls.env["account.journal"].create(
            {"name": "Bank NL", "code": "BNL", "type": "bank"}
        )
        cls.journal.set_bank_account(IBAN)
        cls.bank = FakeBank()
        for name in ("get", "post"):
            patcher = patch.object(requests, name, getattr(cls.bank, name))
            cls.startClassPatcher(patcher)
        cls.cron = cls.env.ref(
            "account_statement_import_online.ir_cron_account_pull_online_bank_statements"
        )

    def connect(self, journal=None, **vals):
        wizard = self.env["pan.bank.connect"].create(
            {
                "journal_id": (journal or self.journal).id,
                "client": "client",
                "secret": "secret",
                "date_from": "2026-12-01",
                **vals,
            }
        )
        action = wizard.action_connect()
        return (journal or self.journal).online_bank_statement_provider_id, action

    def pull(self):
        self.env["online.bank.statement.provider"]._scheduled_pull()

    def lines(self, journal=None):
        return self.env["account.bank.statement.line"].search(
            [("journal_id", "=", (journal or self.journal).id)], order="date, id"
        )

    def texts(self):
        return self.lines().mapped("payment_ref")


@tagged("post_install", "-at_install")
class TestPonto(SyncCase):
    def setUp(self):
        super().setUp()
        self.startPatcher(freeze_time("2026-12-10 12:00:00"))
        self.bank.add("2026-11-30", 10.0, "Before")
        self.bank.add("2026-12-01", 121.0, "Invoice 1")
        self.bank.add("2026-12-05", -50.5, "Rent", name="Landlord")

    def tearDown(self):
        self.bank.__init__()
        super().tearDown()

    def test_connect_and_first_transactions(self):
        provider, action = self.connect()
        self.assertEqual(action["res_model"], "account.bank.statement.line")
        self.assertEqual(action["domain"], [("journal_id", "=", self.journal.id)])
        self.assertEqual(self.texts(), ["Invoice 1", "Rent"])
        self.assertEqual(self.lines().mapped("amount"), [121.0, -50.5])
        self.assertEqual(self.lines()[1].partner_name, "Landlord")
        self.assertEqual(self.lines()[1].account_number, OTHER)
        self.assertFalse(self.lines().statement_id)
        self.assertEqual(set(self.lines().mapped("state")), {"posted"})
        self.assertEqual(provider.next_run, datetime(2026, 12, 10, 18, 0))
        # Nothing is kept in the form
        self.assertFalse(self.env["pan.bank.connect"].search([]).mapped("secret")[0])

    def test_scheduled(self):
        provider, _action = self.connect()
        self.pull()
        asked = len(self.bank.requests)
        self.assertEqual(len(self.lines()), 2)
        with freeze_time("2026-12-10 17:00:00"):
            self.pull()
            self.assertEqual(len(self.bank.requests), asked, "not before its time")
        self.bank.add("2026-12-10", 5.0, "Coffee")
        with freeze_time("2026-12-10 18:30:00"):
            self.pull()
        self.assertEqual(self.texts()[-1], "Coffee")
        self.bank.add("2026-12-09", 6.0, "A day late")
        self.bank.add("2026-12-11", 5.0, "Coffee")
        self.bank.add("2026-12-11", 5.0, "Coffee")
        with freeze_time("2026-12-11 09:00:00"):
            self.pull()
            self.pull()
        self.assertEqual(self.texts().count("Coffee"), 3)
        self.assertEqual(len(self.lines()), 5)
        self.assertGreater(provider.next_run, datetime(2026, 12, 11, 9))

    def test_many_pages(self):
        for number in range(250):
            self.bank.add("2026-12-03", 1.0 + number, f"Page {number}")
        self.connect()
        self.assertEqual(len(self.lines()), 252)
        self.assertEqual(sum(self.lines().mapped("amount")), 70.5 + 250 + 249 * 125)

    def test_late_in_the_evening(self):
        """23:30 in Amsterdam is that day, and so is a day that Ponto writes as 23:00 UTC
        of the day before"""
        self.bank.add("2026-12-07", 1.0, "Evening", time="22:30:00")
        self.bank.add("2026-12-07", 2.0, "Midnight", time="23:00:00")
        self.connect()
        days = {line.payment_ref: str(line.date) for line in self.lines()}
        self.assertEqual(days["Evening"], "2026-12-07")
        self.assertEqual(days["Midnight"], "2026-12-08")

    def test_after_a_file(self):
        """The days that came from a file are not fetched"""
        self.env["account.bank.statement.line"].create(
            {
                "journal_id": self.journal.id,
                "date": "2026-12-01",
                "payment_ref": "Invoice 1 from a file",
                "amount": 121,
            }
        )
        with Form(self.env["pan.bank.connect"]) as form:
            form.journal_id = self.journal
            self.assertEqual(form.acc_number.replace(" ", ""), IBAN)
            self.assertEqual(str(form.date_from), "2026-12-02")
            form.client = " client "
            form.secret = "secret"
        form.record.action_connect()
        self.assertEqual(self.texts(), ["Invoice 1 from a file", "Rent"])
        provider = self.journal.online_bank_statement_provider_id
        provider.write({"ponto_last_identifier": False, "last_successful_run": False})
        with freeze_time("2026-12-10 18:30:00"):
            self.pull()
        self.assertEqual(self.texts(), ["Invoice 1 from a file", "Rent"])

    def test_other_ids_after_new_consent(self):
        """Ponto gives every transaction another id: nothing comes twice, and two equal
        payments stay two"""
        self.bank.add("2026-12-06", 5.0, "Coffee")
        self.bank.add("2026-12-06", 5.0, "Coffee")
        self.connect()
        with freeze_time("2026-12-10 18:30:00"):
            self.pull()
        self.assertEqual(len(self.lines()), 4)
        self.bank.prefix = "new"
        for number in range(20):
            self.bank.add("2026-12-11", 7.0, f"Next {number}")
        with freeze_time("2026-12-11 09:00:00"):
            self.pull()
        self.assertEqual(len(self.lines()), 24)
        self.journal.action_pan_fetch()
        self.assertEqual(len(self.lines()), 24)

    def test_matched_with_the_invoice(self):
        invoice = self.init_invoice(
            "out_invoice", self.partner_a, "2026-12-01", amounts=[133.1], post=False
        )
        invoice.invoice_line_ids.tax_ids = False
        invoice.action_post()
        self.bank.add("2026-12-09", 133.1, invoice.name)
        # The OCA matches nothing in a test that does not ask for it
        self.env = self.env(
            context={**self.env.context, "_test_account_reconcile_oca": True}
        )
        self.connect()
        with self.enter_registry_test_mode():
            self.env.ref(
                "pan_accounting.ir_cron_match_bank_lines"
            ).method_direct_trigger()
        self.env.invalidate_all()
        line = self.lines()[-1]
        self.assertTrue(line.is_reconciled)
        self.assertIn(invoice.payment_state, ("paid", "in_payment"))

    def test_refusals(self):
        with self.assertRaisesRegex(UserError, "client ID"), self.cr.savepoint():
            self.connect(client=False)
        with self.assertRaisesRegex(UserError, "401"), self.cr.savepoint():
            self.connect(secret="wrong")
        self.assertFalse(self.journal.online_bank_statement_provider_id)
        self.bank.accounts = {OTHER: "acc-2"}
        with self.assertRaisesRegex(UserError, OTHER), self.cr.savepoint():
            self.connect()
        self.bank.down = True
        with (
            self.assertRaisesRegex(UserError, "cannot be reached"),
            self.cr.savepoint(),
        ):
            self.connect()
        self.bank.__init__()
        self.company.fiscalyear_lock_date = "2026-12-01"
        with self.assertRaisesRegex(UserError, "locked"), self.cr.savepoint():
            self.connect()
        self.connect(date_from="2026-12-02")
        with self.assertRaisesRegex(UserError, "already"), self.cr.savepoint():
            self.connect(date_from="2026-12-02")

    @mute_logger(SYNC)
    def test_failure_does_not_stop_the_other(self):
        provider, _action = self.connect()
        second = self.env["account.journal"].create(
            {"name": "Second", "code": "BN2", "type": "bank"}
        )
        self.bank.accounts[OTHER] = "acc-2"
        # The second account takes the client of the first, and its number from the form
        other, _action = self.connect(
            second, client=False, secret=False, acc_number=OTHER
        )
        self.assertEqual(other.username, "client")
        self.assertEqual(second.bank_account_id.sanitized_acc_number, OTHER)
        self.bank.add("2026-12-10", 9.0, "Next")
        del self.bank.accounts[IBAN]
        with freeze_time("2026-12-10 18:30:00"):
            self.pull()
        self.assertIn("not found", provider.pan_error)
        self.assertIn("Next", self.lines(second).mapped("payment_ref"))
        self.assertNotIn("Next", self.texts())
        messages = len(provider.message_ids)
        with freeze_time("2026-12-11 08:30:00"):
            self.pull()
        self.assertEqual(len(provider.message_ids), messages, "told once")
        self.assertFalse(provider.activity_ids)
        with freeze_time("2026-12-11 20:30:00"):
            self.pull()
            self.pull()
        self.assertEqual(len(provider.activity_ids), 1)
        # Ten days later it works again, and nothing is missing
        self.bank.accounts[IBAN] = "acc-1"
        with freeze_time("2026-12-21 09:00:00"):
            self.pull()
        self.assertFalse(provider.pan_error or provider.activity_ids)
        self.assertIn("Next", self.texts())

    def test_locked_period(self):
        """A transaction that comes late for a closed month is not lost"""
        self.bank.transactions.clear()
        self.connect()
        self.company.fiscalyear_lock_date = "2026-12-09"
        self.bank.add("2026-12-09", 6.0, "Late")
        self.bank.add("2026-12-10", 7.0, "Now")
        with freeze_time("2026-12-10 18:30:00"):
            self.pull()
        self.assertEqual(set(self.texts()), {"Late", "Now"})

    def test_other_currency_and_company(self):
        """Each company its own bank, and the amounts in the currency of the account"""
        other = self.setup_other_company(name="Other")["company"]
        self.env.user.company_ids += other
        journal = (
            self.env["account.journal"]
            .with_company(other)
            .create(
                {
                    "name": "Euro",
                    "code": "BEU",
                    "type": "bank",
                    "company_id": other.id,
                    "currency_id": self.env.ref("base.EUR").id,
                }
            )
        )
        other.currency_id = self.setup_other_currency("CHF", rates=[])
        self.env["res.currency.rate"].create(
            {
                "name": "2026-01-01",
                "currency_id": other.currency_id.id,
                "company_id": other.id,
                "rate": 2,
            }
        )
        journal.set_bank_account(IBAN)
        self.connect()
        self.connect(journal)
        self.assertEqual(self.lines(journal).mapped("amount"), [121.0, -50.5])
        self.assertEqual(self.lines(journal).company_id, other)
        rent = self.lines(journal)[1].move_id.line_ids
        self.assertEqual(sum(rent.filtered("debit").mapped("debit")), 101.0)
        self.assertEqual(len(self.lines()), 2)

    def test_roles(self):
        provider, _action = self.connect()
        keeper = new_test_user(
            self.env,
            "sync_keeper",
            "account.group_account_user",
            company_id=self.company.id,
        )
        seller = new_test_user(
            self.env,
            "sync_seller",
            "account.group_account_invoice",
            company_id=self.company.id,
        )
        with self.assertRaises(AccessError):
            provider.with_user(keeper).read(["password"])
        with self.assertRaises(AccessError):
            self.env["pan.bank.connect"].with_user(keeper).create(
                {"journal_id": self.journal.id, "date_from": "2026-12-01"}
            )
        with Form(provider.with_user(keeper)) as form:
            self.assertNotIn("password", form._view["fields"])
        self.bank.add("2026-12-10", 5.0, "Coffee")
        journal = self.journal.with_user(keeper)
        action = journal.action_pan_fetch()
        self.assertEqual(action["params"]["message"], "New transactions: 1")
        with self.assertRaises(AccessError):
            self.journal.with_user(seller).action_pan_fetch()
        for user in (keeper, seller):
            data = json.loads(self.journal.with_user(user).kanban_dashboard)
            self.assertTrue(data["pan_connected"])
            self.assertFalse(data["pan_failed"])

    def test_removed_connection(self):
        provider, _action = self.connect()
        provider.unlink()
        self.assertFalse(self.journal.online_bank_statement_provider_id)
        self.assertEqual(len(self.lines()), 2)
        self.connect(date_from="2026-12-06")
        self.assertEqual(len(self.lines()), 2)


@tagged("post_install", "-at_install")
class TestGoCardless(SyncCase, HttpCase):
    def setUp(self):
        super().setUp()
        self.bank.__init__()
        today = fields.Date.today()
        self.days = [str(today - timedelta(days=back)) for back in (40, 5, 1)]
        for number, day in enumerate(self.days):
            self.bank.add(day, 10.0 + number, f"Payment {number}")

    def consent(self):
        provider, action = self.connect(service="gocardless", date_from=self.days[1])
        self.assertEqual(action["tag"], "online_sync_institution_selector_gocardless")
        self.assertEqual(action["context"]["institutions"][0]["id"], "FAKE_NL")
        self.assertEqual(self.texts(), [])
        # What the screen does when the user picks a bank
        provider.write({"gocardless_institution_id": "FAKE_NL"})
        link = provider.action_check_gocardless_agreement()
        self.assertEqual(link, "https://fake.example/consent")
        self.assertTrue(provider._gocardless_finish_requisition())
        return provider

    def test_from_consent_to_transactions(self):
        provider = self.consent()
        self.bank.requests.clear()
        self.pull()
        self.assertEqual(self.texts(), ["Payment 1", "Payment 2"])
        asked = [r for r in self.bank.requests if r[1].endswith("transactions/")]
        self.assertLessEqual(len(asked), 2, "GoCardless allows four a day")
        # Other ids for the same transactions
        self.bank.prefix = "new"
        self.bank.add(self.days[2], 12.0, "Payment 2")
        provider.next_run = fields.Datetime.now()
        self.pull()
        self.assertEqual(self.texts(), ["Payment 1", "Payment 2", "Payment 2"])

    @mute_logger(SYNC)
    def test_consent_ends(self):
        """The days without a consent come after it is renewed"""
        provider = self.consent()
        self.pull()
        provider.gocardless_requisition_expiration = fields.Datetime.now()
        self.bank.add(str(fields.Date.today()), 3.0, "In between")
        provider.next_run = fields.Datetime.now()
        self.pull()
        self.assertIn("Renew", provider.pan_error)
        self.assertNotIn("In between", self.texts())
        with self.assertRaisesRegex(UserError, "Renew"):
            self.journal.action_pan_fetch()
        provider.action_check_gocardless_agreement()
        provider._gocardless_finish_requisition()
        self.pull()
        self.assertIn("In between", self.texts())
        self.assertFalse(provider.pan_error)

    @mute_logger(SYNC)
    def test_no_answer(self):
        """An error of the service is not an empty day"""
        provider = self.consent()
        for status in (500, 429):
            self.bank.status = status
            provider.next_run = fields.Datetime.now()
            self.pull()
            self.assertTrue(provider.pan_error)
        self.bank.status = 200
        provider.next_run = fields.Datetime.now()
        self.pull()
        self.assertEqual(len(self.lines()), 2)

    def test_renew_in_time(self):
        provider = self.consent()
        provider.gocardless_requisition_expiration = fields.Datetime.now() + timedelta(
            5
        )
        self.pull()
        self.assertEqual(len(provider.activity_ids), 1)
        provider.action_check_gocardless_agreement()
        provider._gocardless_finish_requisition()
        self.assertFalse(provider.activity_ids)

    def test_wrong_client(self):
        with self.assertRaisesRegex(UserError, "does not accept"):
            self.connect(service="gocardless", secret="wrong")

    def test_public_page(self):
        """The page that the bank sends the user back to is open to anybody: without the
        reference it does nothing, to no connection"""
        provider, _action = self.connect(date_from=self.days[1])
        provider.gocardless_requisition_ref = False
        asked = len(self.bank.requests)
        self.url_open("/gocardless/response?ref=", allow_redirects=False)
        self.assertEqual(len(self.bank.requests), asked)
        self.assertEqual(provider.service, "ponto")
