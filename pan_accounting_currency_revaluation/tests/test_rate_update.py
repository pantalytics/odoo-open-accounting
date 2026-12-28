# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""OCA's currency_rate_update brings the rates of the European Central Bank, and the
revaluation uses them. The answer of the bank is made up here: nothing goes out."""

import io
from datetime import date
from unittest.mock import patch

from freezegun import freeze_time

from odoo import Command
from odoo.tests import new_test_user, tagged

from odoo.addons.account.tests.common import AccountTestInvoicingCommon

URLOPEN = (
    "odoo.addons.currency_rate_update.models.res_currency_rate_provider_ECB.urlopen"
)
# units per euro
ECB = {
    "2026-05-28": {"USD": "1.2500", "GBP": "0.8000", "JPY": "160.00"},
    "2026-05-29": {"USD": "1.1000", "GBP": "0.8800", "JPY": "165.00"},
    "2026-06-01": {"USD": "1.0000", "GBP": "0.5000", "JPY": "170.00"},
}


def answer(*_args, **_kwargs):
    days = "".join(
        f'<Cube time="{day}">'
        + "".join(f'<Cube currency="{c}" rate="{r}"/>' for c, r in rates.items())
        + "</Cube>"
        for day, rates in sorted(ECB.items(), reverse=True)
    )
    return io.BytesIO(
        b'<?xml version="1.0" encoding="UTF-8"?><gesmes:Envelope '
        b'xmlns:gesmes="http://www.gesmes.org/xml/2002-08-01" '
        b'xmlns="http://www.ecb.int/vocabulary/2002-08-01/eurofxref"><Cube>'
        + days.encode()
        + b"</Cube></gesmes:Envelope>"
    )


@tagged("post_install", "-at_install")
@freeze_time("2026-06-02")
class TestRateUpdate(AccountTestInvoicingCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        if "res.currency.rate.provider" not in cls.env:
            cls.skipTest(cls, "currency_rate_update of OCA/currency is not installed")
        cls.company = cls.company_data["company"]
        cls.eur, cls.usd, cls.gbp = (
            cls.env.ref(f"base.{name}") for name in ("EUR", "USD", "GBP")
        )
        (cls.eur + cls.usd + cls.gbp).active = True
        cls.env["res.currency.rate"].search([]).unlink()
        cls.company.currency_id = cls.eur
        cls.provider = cls.env["res.currency.rate.provider"].create(
            {
                "company_id": cls.company.id,
                "service": "ECB",
                "currency_ids": [Command.set((cls.usd + cls.gbp).ids)],
                "last_successful_run": "2026-05-27",
            }
        )

    def rates(self):
        self.env.flush_all()
        self.env.cr.execute(
            """SELECT r.name, c.name, r.rate::float8 FROM res_currency_rate r
                 JOIN res_currency c ON c.id = r.currency_id
                WHERE r.company_id = %s""",
            (self.company.id,),
        )
        return {(str(day), name): rate for day, name, rate in self.env.cr.fetchall()}

    def expected(self):
        return {
            (day, name): float(rates[name])
            for day, rates in ECB.items()
            for name in ("USD", "GBP")
        }

    def test_at_night(self):
        """The scheduled action fetches every day since the last time, once"""
        with patch(URLOPEN, side_effect=answer) as call:
            self.env["res.currency.rate.provider"]._scheduled_update()
            self.assertEqual(self.rates(), self.expected())
            self.assertEqual(self.provider.last_successful_run, date(2026, 6, 1))
            self.env["res.currency.rate.provider"]._scheduled_update()
        self.assertEqual(self.rates(), self.expected())
        self.assertTrue(call.called)

    def test_by_the_administrator_of_accounting(self):
        user = new_test_user(
            self.env,
            "rates",
            "account.group_account_manager",
            company_id=self.company.id,
        )
        with patch(URLOPEN, side_effect=answer):
            self.env["res.currency.rate.update.wizard"].with_user(user).create(
                {
                    "date_from": "2026-05-28",
                    "date_to": "2026-06-01",
                    "provider_ids": [Command.set(self.provider.ids)],
                }
            ).action_update()
        self.assertEqual(self.rates(), self.expected())

    def test_no_answer(self):
        """The books keep the rates they have, and the provider says what went wrong"""
        with (
            patch(URLOPEN, side_effect=OSError("no line")),
            self.assertLogs("odoo.addons.currency_rate_update", "WARNING"),
        ):
            self.env["res.currency.rate.provider"]._scheduled_update()
        self.assertEqual(self.rates(), {})
        self.assertIn("no line", self.provider.message_ids[0].body)

    def test_revaluation(self):
        """1,100 dollars of 28 May are 880 euro in the books. The last rate of May is that
        of Friday the 29th: 1,000 euro on Sunday the 31st, so 120 gain. And 440 pounds to
        pay: 550 in the books and 500 on the 31st, so 50 gain."""
        with patch(URLOPEN, side_effect=answer):
            self.env["res.currency.rate.provider"]._scheduled_update()
        for kind, amount, currency in (
            ("out_invoice", 1100, self.usd),
            ("in_invoice", 440, self.gbp),
        ):
            self.env["account.move"].create(
                {
                    "move_type": kind,
                    "partner_id": self.partner_a.id,
                    "invoice_date": "2026-05-28",
                    "date": "2026-05-28",
                    "currency_id": currency.id,
                    "invoice_line_ids": [
                        Command.create(
                            {"name": "x", "price_unit": amount, "tax_ids": False}
                        )
                    ],
                }
            ).action_post()
        report = self.env["pan.revaluation"].create(
            {"date": "2026-05-31", "company_id": self.company.id}
        )
        self.assertAlmostEqual(report.difference, 170, 2)
        entries = self.env["account.move"].search(report.action_book()["domain"])
        self.assertEqual(
            sorted(map(str, entries.mapped("date"))), ["2026-05-31", "2026-06-01"]
        )
        self.env.flush_all()
        self.env.cr.execute(
            """SELECT a.account_type, SUM(l.balance)::float8 FROM account_move_line l
                 JOIN account_account a ON a.id = l.account_id
                WHERE l.company_id = %s AND l.date <= '2026-05-31'
                  AND l.parent_state = 'posted'
                  AND a.account_type IN ('asset_receivable', 'liability_payable')
             GROUP BY a.account_type""",
            (self.company.id,),
        )
        self.assertEqual(
            dict(self.env.cr.fetchall()),
            {"asset_receivable": 1000, "liability_payable": -500},
        )
