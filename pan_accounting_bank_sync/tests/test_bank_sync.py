# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""A bank that lives in this file: it answers as Ponto and GoCardless write that they do.
Nothing here goes over the network."""

import json
from datetime import datetime, timedelta
from unittest.mock import patch

import requests
from freezegun import freeze_time
from psycopg2.errors import SerializationFailure

from odoo import Command, fields
from odoo.exceptions import AccessError, UserError
from odoo.tests import Form, HttpCase, new_test_user, tagged
from odoo.tools import mute_logger

from odoo.addons.account.tests.common import AccountTestInvoicingCommon
from odoo.addons.pan_accounting_bank_sync.hooks import uninstall_hook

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
        self.refused = False
        self.currency = "EUR"
        self.declined = False
        self.no_ids = False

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
                            "currency": item.get("currency", "EUR"),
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
        if path == "token/refresh":
            if self.refused:
                return Answer({"detail": "Token is invalid"}, 401)
            return Answer({"access": "b", "access_expires": 86400})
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
            ids = [] if self.declined else list(self.accounts.values())
            return Answer({"id": "req-1", "accounts": ids, "agreement": "agr-1"})
        if path == "agreements/enduser/agr-1":
            now = datetime.now().strftime("%Y-%m-%dT%H:%M:%S.%fZ")
            return Answer({"accepted": now, "access_valid_for_days": 90})
        for iban, key in self.accounts.items():
            if path == f"accounts/{key}":
                return Answer({"id": key, "iban": iban})
            if path == f"accounts/{key}/details":
                return Answer({"account": {"iban": iban, "currency": self.currency}})
            if path == f"accounts/{key}/transactions":
                return Answer(
                    {
                        "transactions": {
                            "booked": [
                                {
                                    "transactionId": None
                                    if self.no_ids
                                    else item.get("id", self._id(item)),
                                    "internalTransactionId": item.get("internal"),
                                    "entryReference": item.get("reference"),
                                    "bookingDate": item["day"],
                                    "transactionAmount": {
                                        "amount": str(item["amount"]),
                                        "currency": item.get("currency", "EUR"),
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

    def test_somebody_has_the_bank_open(self):
        """The other banks go on, nobody hears of an error, and this one comes later"""
        provider, _action = self.connect()
        journal = self.journal.copy({"name": "Second", "code": "BN2"})
        journal.set_bank_account(OTHER)
        self.bank.accounts[OTHER] = "acc-2"
        second, _action = self.connect(journal)
        providers = provider + second
        providers.next_run = "2026-12-10 11:00:00"
        self.bank.add("2026-12-09", 7.0, "New")
        with (
            patch(f"{SYNC}.take_free", lambda records: records - provider),
            self.enter_registry_test_mode(),
        ):
            self.cron.method_direct_trigger()
        self.env.invalidate_all()
        self.assertNotIn("New", self.texts())
        self.assertIn("New", self.lines(journal).mapped("payment_ref"))
        self.assertFalse(providers.activity_ids)
        with (
            patch.object(
                type(provider),
                "_pan_since",
                side_effect=SerializationFailure("changed"),
            ),
            patch(f"{SYNC}.try_again") as again,
            self.enter_registry_test_mode(),
        ):
            self.cron.method_direct_trigger()
        self.assertTrue(again.called)
        with self.enter_registry_test_mode():
            self.cron.method_direct_trigger()
        self.env.invalidate_all()
        self.assertIn("New", self.texts())
        self.assertFalse(providers.activity_ids)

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
        self.assertIn("A day late", self.texts())
        self.assertEqual(len(self.lines()), 6)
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
        """What came from a file is not booked again, also when its texts differ. What is
        of the last day and was not in the file yet does come."""
        self.env["account.bank.statement.line"].create(
            {
                "journal_id": self.journal.id,
                "date": "2026-12-01",
                "payment_ref": "Invoice 1 from a file",
                "amount": 121,
            }
        )
        self.bank.add("2026-12-01", 121.0, "Same amount, later that day")
        self.bank.add("2026-12-01", 8.0, "Afternoon")
        with Form(self.env["pan.bank.connect"]) as form:
            form.journal_id = self.journal
            self.assertEqual(form.acc_number.replace(" ", ""), IBAN)
            self.assertEqual(str(form.date_from), "2026-12-01")
            form.client = " client "
            form.secret = "secret"
        form.record.action_connect()
        found = self.lines().mapped(lambda line: (str(line.date), line.amount))
        expected = [
            ("2026-12-01", 121.0),
            ("2026-12-01", 121.0),
            ("2026-12-01", 8.0),
            ("2026-12-05", -50.5),
        ]
        self.assertEqual(sorted(found), sorted(expected))
        provider = self.journal.online_bank_statement_provider_id
        provider.write({"ponto_last_identifier": False, "last_successful_run": False})
        with freeze_time("2026-12-10 18:30:00"):
            self.pull()
        self.assertEqual(len(self.lines()), 4)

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

    def test_changed_or_deleted_by_the_user(self):
        """Not again, whatever happened with it, also when the bank gives other ids"""
        self.connect()
        first, second = self.lines()
        first.payment_ref = "Lunch with the team"
        second.unlink()
        with freeze_time("2026-12-10 18:30:00"):
            self.pull()
        self.assertEqual(self.lines(), first)
        self.bank.prefix = "new"
        with freeze_time("2026-12-11 09:00:00"):
            self.pull()
            self.journal.action_pan_fetch()
        self.assertEqual(self.lines(), first)
        # Asked for these days, what was deleted comes back
        self.journal.online_bank_statement_provider_id._pull(
            fields.Datetime.to_datetime("2026-12-01"),
            fields.Datetime.to_datetime("2026-12-12"),
        )
        self.assertEqual(len(self.lines()), 2)

    def test_second_equal_payment(self):
        """The bank writes the account number with spaces"""
        spaced = "NL20 INGB 0001 2345 67"
        self.bank.add("2026-12-09", 25.0, "Entry fee", account=spaced)
        self.connect()
        self.bank.add("2026-12-09", 25.0, "Entry fee", account=spaced)
        for day in ("2026-12-10 18:30:00", "2026-12-11 09:00:00"):
            with freeze_time(day):
                self.pull()
            self.assertEqual(self.texts().count("Entry fee"), 2)

    def test_other_text_with_other_ids(self):
        self.connect()
        self.bank.prefix = "new"
        self.bank.transactions[0]["text"] = "Another text"
        self.bank.transactions[1]["account"] = None
        self.bank.add("2026-12-08", self.bank.transactions[1]["amount"], "One more")
        for day in ("2026-12-10 18:30:00", "2026-12-11 09:00:00"):
            with freeze_time(day):
                self.pull()
            self.assertEqual(len(self.lines()), 3)

    def test_other_payment_after_a_deleted_one(self):
        """The bank takes a reservation back, and another payment has its amount"""
        self.bank.add("2026-12-10", 25.0, "Card reservation")
        self.connect()
        self.bank.transactions.pop()
        self.lines()[-1].unlink()
        self.bank.add("2026-12-10", 25.0, "Invoice 42")
        self.bank.transactions[-1]["nr"] = 42
        with freeze_time("2026-12-10 18:30:00"):
            self.pull()
        self.assertEqual(self.texts()[-1], "Invoice 42")
        self.assertEqual(len(self.lines()), 3)

    def test_moved_and_then_other_ids(self):
        self.bank.add("2026-12-05", 100.0, "Invoice 7")
        self.connect()
        self.bank.transactions[-1]["day"] = "2026-12-07"
        for prefix, day in (("tx", "2026-12-10 18:30:00"), ("new", "2026-12-11 09:00")):
            self.bank.prefix = prefix
            with freeze_time(day):
                self.pull()
            self.assertEqual(self.texts().count("Invoice 7"), 1)

    def test_other_text_and_an_equal_payment(self):
        """The new one is booked with its own text"""
        self.bank.add("2026-12-09", 25.0, "Shop", account=None)
        self.connect()
        self.bank.transactions[-1].update(text="Shop Amsterdam", nr=50)
        self.bank.add("2026-12-09", 25.0, "Customer 9", account=None)
        self.bank.transactions.insert(0, self.bank.transactions.pop())
        with freeze_time("2026-12-10 18:30:00"):
            self.pull()
        texts = self.texts()
        self.assertEqual(len(texts), 4)
        self.assertIn("Shop", texts)
        self.assertIn("Customer 9", texts)

    def test_ids_that_come_back(self):
        """Then a second equal payment is still a second one"""
        self.connect()
        last = self.bank.transactions[-1]
        for prefix, day in (("zz", "2026-12-10 18:30:00"), ("tx", "2026-12-11 09:00")):
            self.bank.prefix = prefix
            with freeze_time(day):
                self.pull()
        self.bank.add(last["day"], last["amount"], last["text"])
        with freeze_time("2026-12-11 18:00:00"):
            self.pull()
        self.assertEqual(len(self.lines()), 3)

    def test_file_lines_changed_after_the_connection(self):
        Line = self.env["account.bank.statement.line"]
        lines = Line.create(
            [
                {
                    "journal_id": self.journal.id,
                    "date": day,
                    "amount": amount,
                    "payment_ref": text,
                    "account_number": OTHER,
                }
                for day, amount, text in (
                    ("2026-12-01", 121.0, "Another text in the file"),
                    ("2026-12-05", -50.5, "Rent"),
                )
            ]
        )
        self.connect()
        self.assertEqual(self.lines(), lines)
        lines[0].write({"payment_ref": "Renamed", "date": "2026-12-02"})
        lines[1].unlink()
        for prefix, day in (("tx", "2026-12-10 18:30:00"), ("new", "2026-12-11 09:00")):
            self.bank.prefix = prefix
            with freeze_time(day):
                self.pull()
            self.assertEqual(self.lines(), lines[0])

    def test_booked_before_it_was_kept(self):
        """As with the OCA module alone, or after an uninstall"""
        self.connect()
        self.env["pan.bank.transaction"].sudo().search([]).unlink()
        with freeze_time("2026-12-10 18:30:00"):
            self.pull()
        self.assertEqual(len(self.lines()), 2)
        self.lines()[0].payment_ref = "Renamed"
        self.lines()[1].unlink()
        with freeze_time("2026-12-11 09:00:00"):
            self.pull()
        self.assertEqual(self.texts(), ["Renamed"])

    def test_journal_of_another_company(self):
        """Its account number is not told"""
        other = self.setup_other_company()["company"]
        user = new_test_user(
            self.env,
            "sync_other",
            "account.group_account_manager",
            company_id=other.id,
            company_ids=[Command.set(other.ids)],
        )
        with self.assertRaises(AccessError):
            self.env["pan.bank.connect"].with_user(user).create(
                {"journal_id": self.journal.id}
            )

    def test_late_in_a_locked_month(self):
        """Odoo books it in the open month. With another id it is still the same one"""
        self.connect()
        self.lines().unlink()
        self.company.fiscalyear_lock_date = "2026-12-08"
        self.bank.add("2026-12-08", 20.0, "Late")
        for number, day in enumerate(("11", "12", "13")):
            self.bank.prefix = f"id{number}"
            with freeze_time(f"2026-12-{day} 09:00:00"):
                self.pull()
            self.assertEqual(self.texts(), ["Late"])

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
        with self.assertRaisesRegex(UserError, "does not accept"), self.cr.savepoint():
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

    def test_connected_again_the_same_day(self):
        self.bank.add("2026-12-10", 5.0, "Morning")
        provider, _action = self.connect()
        provider.unlink()
        self.bank.add("2026-12-10", 300.0, "Afternoon")
        self.bank.prefix = "new"
        with Form(self.env["pan.bank.connect"]) as form:
            form.journal_id = self.journal
            self.assertEqual(str(form.date_from), "2026-12-10")
            form.client, form.secret = "client", "secret"
        form.record.action_connect()
        self.assertEqual(self.lines().mapped("amount"), [121.0, -50.5, 5.0, 300.0])

    def test_first_day_is_not_in_the_future(self):
        self.env["account.bank.statement.line"].create(
            {
                "journal_id": self.journal.id,
                "date": "2027-02-01",
                "payment_ref": "Typed",
                "amount": 1,
            }
        )
        self.assertEqual(str(self.journal._pan_first_day_to_fetch()), "2026-12-10")

    def test_account_in_another_currency(self):
        self.company.currency_id = self.env.ref("base.USD")
        with self.assertRaisesRegex(UserError, "in EUR"), self.cr.savepoint():
            self.connect()
        self.assertFalse(self.lines())
        self.journal.currency_id = self.env.ref("base.EUR")
        self.connect()
        self.assertEqual(len(self.lines()), 2)

    def test_archived_connection_and_copy(self):
        provider, _action = self.connect()
        copy = self.journal.copy()
        self.assertFalse(copy.online_bank_statement_provider_id)
        self.assertFalse(copy.online_bank_statement_provider)
        provider.active = False
        self.bank.client = ("new", "one")
        self.bank.add("2026-12-10", 5.0, "Coffee")
        again, _action = self.connect(client="new", secret="one")
        self.assertEqual(again, provider)
        self.assertTrue(provider.active)
        self.assertEqual(len(self.lines()), 3)

    @mute_logger("odoo.addons.pan_accounting_bank_sync.models.account_journal")
    def test_odd_answers(self):
        self.connect()

        def page(url, **kwargs):
            answer = Answer({})
            answer.text = "<html>"
            return answer

        for name in ("get", "post"):
            with (
                patch.object(requests, name, page),
                self.assertRaisesRegex(UserError, "cannot be reached"),
                self.cr.savepoint(),
            ):
                self.journal.action_pan_fetch()

    def test_uninstall_forgets_the_client(self):
        provider, _action = self.connect()
        uninstall_hook(self.env)
        self.assertFalse(provider.username or provider.password or provider.active)


@tagged("post_install", "-at_install")
class TestGoCardless(SyncCase, HttpCase):
    def setUp(self):
        super().setUp()
        self.bank.__init__()
        today = fields.Date.today()
        self.days = [str(today - timedelta(days=back)) for back in (40, 5, 1)]
        for number, day in enumerate(self.days):
            self.bank.add(day, 10.0 + number, f"Payment {number}")

    def consent(self, date_from=None):
        provider, action = self.connect(
            service="gocardless", date_from=date_from or self.days[1]
        )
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

    def test_booked_late_last_month(self):
        """The cron brings what the bank books in the month before, and stays within four
        times a day"""
        self.bank.__init__()
        with freeze_time("2026-10-30 09:00:00") as clock:
            provider, _action = self.connect(
                service="gocardless", date_from="2026-10-20"
            )
            provider.write({"gocardless_institution_id": "FAKE_NL"})
            provider.action_check_gocardless_agreement()
            provider._gocardless_finish_requisition()
            self.pull()
            for day in range(5):
                asked = len(self.bank.requests)
                for hour in (1, 9, 17):
                    clock.move_to(f"2026-11-0{day + 1} {hour:02}:30:00")
                    self.pull()
                    if (day, hour) == (0, 9):
                        self.bank.add("2026-10-31", 500.0, "Late")
                today = [
                    request
                    for request in self.bank.requests[asked:]
                    if request[1].endswith("transactions/")
                ]
                self.assertLessEqual(len(today), 4)
        self.assertEqual(self.texts(), ["Late"])

    def test_account_in_another_currency(self):
        self.bank.currency = "USD"
        self.consent()
        with self.assertRaisesRegex(UserError, "in USD"):
            self.journal.action_pan_fetch()
        self.assertFalse(self.lines())

    def test_one_payment_in_another_currency(self):
        dollar = self.env.ref("base.USD")
        dollar.active = True
        self.env["res.currency.rate"].create(
            {
                "name": "2020-01-01",
                "currency_id": dollar.id,
                "company_id": self.company.id,
                "rate": 2,
            }
        )
        self.bank.transactions[2]["currency"] = "USD"
        self.consent()
        self.journal.action_pan_fetch()
        self.assertEqual(self.lines().mapped("amount"), [11.0, 6.0])

    def test_one_reference_twice(self):
        for item in self.bank.transactions:
            item["reference"] = "SAME"
        self.consent()
        self.journal.action_pan_fetch()
        self.journal.action_pan_fetch()
        self.assertEqual(self.texts(), ["Payment 1", "Payment 2"])

    def test_one_reference_every_month(self):
        """The number of a contract is not the number of a transaction"""
        self.bank.transactions.clear()
        first = fields.Date.to_date(self.days[2])
        for day, text in ((first, "Rent 1"), (first + timedelta(35), "Rent 2")):
            self.bank.add(str(day), -100.0, text)
            self.bank.transactions[-1]["reference"] = "SO-77"
        self.consent()
        self.journal.action_pan_fetch()
        self.assertEqual(self.texts(), ["Rent 1"])
        for days in (36, 37):
            with freeze_time(first + timedelta(days)):
                self.pull()
            self.assertEqual(self.texts(), ["Rent 1", "Rent 2"])

    def test_no_ids_at_all(self):
        """Nor a difference between two of them: they are all booked, once"""
        self.bank.no_ids = True
        self.bank.add(self.days[2], 5.0, "Coffee")
        self.bank.add(self.days[2], 5.0, "Coffee")
        self.consent()
        for _again in range(3):
            self.journal.action_pan_fetch()
            self.assertEqual(
                self.texts(), ["Payment 1", "Payment 2", "Coffee", "Coffee"]
            )
        self.bank.add(self.days[2], 5.0, "Coffee")
        self.journal.action_pan_fetch()
        self.assertEqual(len(self.lines()), 5)

    def test_other_rate_or_day(self):
        """The rate comes in later, or the bank moves it a day: still one payment"""
        currency = self.setup_other_currency("USD", rates=[("2020-01-01", 1.1)])
        self.bank.add(self.days[2], 110.0, "Dollars")
        self.bank.transactions[-1]["currency"] = "USD"
        self.consent()
        self.journal.action_pan_fetch()
        self.assertEqual(self.lines()[-1].amount, 100)
        currency.rate_ids.create(
            {
                "currency_id": currency.id,
                "company_id": self.company.id,
                "name": self.days[2],
                "rate": 1.25,
            }
        )
        self.journal.action_pan_fetch()
        self.assertEqual(len(self.lines()), 3)
        self.bank.prefix = "new"
        self.journal.action_pan_fetch()
        self.assertEqual(len(self.lines()), 3)
        self.bank.transactions[-1]["day"] = str(fields.Date.today())
        self.journal.action_pan_fetch()
        self.assertEqual(len(self.lines()), 3)

    def test_reference_of_the_contract(self):
        """Its only id is the reference of the contract: twice in one month, and again in
        the next"""
        self.bank.no_ids = True
        self.bank.transactions.clear()
        for day in ("2026-11-03", "2026-11-20", "2026-12-03"):
            self.bank.add(day, -100.0, "Rent")
            self.bank.transactions[-1]["reference"] = "MND1"
        everything = list(self.bank.transactions)
        with freeze_time("2026-11-04 09:00:00"):
            self.bank.transactions = everything[:1]
            self.consent(date_from="2026-11-01")
            self.journal.action_pan_fetch()
        for count, day in ((2, "2026-11-21"), (3, "2026-12-04"), (3, "2026-12-05")):
            self.bank.transactions = everything[:count]
            with freeze_time(f"{day} 09:00:00"):
                self.pull()
            self.assertEqual(len(self.lines()), count)

    def test_id_used_again(self):
        self.bank.transactions.clear()
        for number, day in enumerate(("2026-11-20", "2026-12-20")):
            self.bank.add(day, -100.0, "Rent")
            self.bank.transactions[-1].update(id="RENT", internal=f"own-{number}")
        with freeze_time("2026-12-21 09:00:00"):
            self.consent(date_from="2026-11-01")
            for _again in range(2):
                self.journal.action_pan_fetch()
                self.assertEqual(len(self.lines()), 2)

    def test_asked_for_one_day(self):
        """What was deleted on the other days of that month stays away"""
        self.consent()
        self.journal.action_pan_fetch()
        first, second = self.lines()
        self.assertNotEqual(first.date, second.date)
        day = first.date
        (first + second).unlink()
        self.journal.online_bank_statement_provider_id._pull(
            fields.Datetime.to_datetime(day),
            fields.Datetime.to_datetime(day).replace(hour=20),
        )
        self.assertEqual(self.lines().mapped("date"), [day])

    def test_refresh_refused(self):
        provider = self.consent()
        provider.gocardless_token_expiration = fields.Datetime.now() - timedelta(1)
        self.bank.refused = True
        self.journal.action_pan_fetch()
        self.assertEqual(len(self.lines()), 2)
        provider.password = "other"
        self.assertFalse(provider.gocardless_token or provider.gocardless_refresh_token)

    @mute_logger(SYNC)
    def test_renewal_that_is_cancelled(self):
        """The consent that was there still counts"""
        provider = self.consent()
        until = provider.gocardless_requisition_expiration
        reference = provider.gocardless_requisition_ref
        for declined, status in ((True, 200), (False, 500)):
            provider.action_check_gocardless_agreement()
            self.bank.declined, self.bank.status = declined, status
            self.assertFalse(provider._gocardless_finish_requisition())
            self.bank.declined, self.bank.status = False, 200
            self.assertEqual(provider.gocardless_requisition_expiration, until)
            self.journal.action_pan_fetch()
            self.assertEqual(len(self.lines()), 2)
        self.assertEqual(provider.pan_requisition_ref, reference)
        self.assertTrue(provider._gocardless_finish_requisition())
        self.assertFalse(provider.pan_requisition_ref)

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
