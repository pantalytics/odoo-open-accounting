# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from datetime import timedelta

from dateutil.relativedelta import relativedelta

from odoo.exceptions import UserError, ValidationError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import CREDITOR, IBANS, OTHER_CREDITOR, DirectDebitCommon


@tagged("post_install", "-at_install")
class TestMandate(DirectDebitCommon):
    def expire(self):
        self.env["account.banking.mandate"]._sdd_mandate_set_state_to_expired()

    # Setup ---------------------------------------------------------------------

    def test_the_bank_journal_can_collect_at_once(self):
        self.assertEqual(len(self.method), 1)
        self.assertTrue(self.method.payment_account_id.reconcile)
        self.assertTrue(self.method.default_batch_booking)
        self.bank.bank_account_id = self.account(
            self.company.partner_id, "NL02ABNA0123456789"
        )
        self.assertEqual(self.direct_debit(self.bank), self.method, "not twice")

    def test_creditor_identifier(self):
        for typed in ("nl79 zzz 99999999 0000", "NL79-ZZZ-999999990000"):
            self.company.sepa_creditor_identifier = typed
            self.assertEqual(self.company.sepa_creditor_identifier, CREDITOR)
        self.method.sepa_creditor_identifier = "de98 zzz 09999999999"
        self.assertEqual(self.method.sepa_creditor_identifier, OTHER_CREDITOR)
        for wrong in ("NL78ZZZ999999990000", "NL79ZZZ999999990001", "12345"):
            with self.assertRaises(ValidationError):
                self.company.sepa_creditor_identifier = wrong

    # Taken over from another system ----------------------------------------------

    def test_taken_over_as_it_was(self):
        """What a migration writes is what stays: nothing is sent, counted or changed"""
        sequence = self.env["ir.sequence"].search(
            [("code", "=", "account.banking.mandate")], limit=1
        )
        number = sequence.number_next_actual
        mails = self.env["mail.mail"].search_count([])
        customer = self.customers[0]
        customer.property_inbound_payment_method_line_id = False
        signed, last = self.today - relativedelta(years=5), self.today - timedelta(90)
        base = {
            "partner_id": customer.id,
            "partner_bank_id": customer.bank_ids.id,
            "company_id": self.company.id,
            "signature_date": signed,
        }
        cases = [
            {"state": "valid", "format": "sepa_core", "last_debit_date": last},
            {"state": "valid", "format": "sepa_b2b", "pan_collected": True},
            {"state": "valid", "signature_date": self.today, "pan_collected": False},
            {"state": "draft", "signature_date": False, "partner_bank_id": False},
            {"state": "cancel", "last_debit_date": last},
            {"state": "expired", "last_debit_date": last, "pan_end_date": last},
            {"state": "valid", "pan_end_date": self.today + timedelta(5)},
        ]
        given = [
            {**base, "unique_mandate_reference": f"old/ref {i}", **case}
            for i, case in enumerate(cases)
        ]
        mandates = self.env["account.banking.mandate"].create(
            [dict(vals) for vals in given]
        )
        for mandate, vals in zip(mandates, given, strict=True):
            for name, value in vals.items():
                has = mandate[name]
                self.assertEqual(has.id if name.endswith("_id") else has, value, name)
        self.assertEqual(
            mandates.mapped("pan_collected"),
            [True, True, False, False, True, True, False],
        )
        self.assertFalse(any(mandates.mapped("pan_account_changed")))
        self.env.flush_all()
        self.assertEqual(sequence.number_next_actual, number)
        self.assertEqual(self.env["mail.mail"].search_count([]), mails)
        self.assertFalse(customer.property_inbound_payment_method_line_id)
        self.expire()
        self.assertEqual(
            mandates.mapped("state"),
            # The last was signed five years ago and never used
            ["valid", "valid", "valid", "draft", "cancel", "expired", "expired"],
        )

    def test_reference_that_is_too_long(self):
        with self.assertRaisesRegex(ValidationError, "35"):
            self.mandate(unique_mandate_reference="X" * 36)
        self.assertEqual(
            len(
                self.mandate(unique_mandate_reference="X" * 35).unique_mandate_reference
            ),
            35,
        )

    # Its life ------------------------------------------------------------------

    def test_validate_makes_the_customer_pay_by_direct_debit(self):
        customer = self.customers[1]
        customer.property_inbound_payment_method_line_id = False
        self.mandate(customer)
        self.assertEqual(customer.property_inbound_payment_method_line_id, self.method)
        other = self.bank.inbound_payment_method_line_ids - self.method
        customer = self.customers[2]
        customer.property_inbound_payment_method_line_id = other[:1]
        self.mandate(customer)
        self.assertEqual(customer.property_inbound_payment_method_line_id, other[:1])

    def test_expiry(self):
        """36 months after the last collection, to the day"""
        limit = self.today - relativedelta(months=36)
        mandates = self.browse_all(
            self.mandate(signature_date=limit, unique_mandate_reference="A"),
            self.mandate(
                signature_date=limit - timedelta(1), unique_mandate_reference="B"
            ),
            self.mandate(
                signature_date=limit - timedelta(500),
                last_debit_date=limit,
                unique_mandate_reference="C",
            ),
            self.mandate(
                signature_date=limit - timedelta(500),
                last_debit_date=limit - timedelta(1),
                unique_mandate_reference="D",
            ),
            self.mandate(pan_end_date=self.today, unique_mandate_reference="E"),
            self.mandate(
                pan_end_date=self.today - timedelta(1), unique_mandate_reference="F"
            ),
        )
        self.expire()
        self.assertEqual(
            mandates.mapped("state"),
            ["valid", "expired", "valid", "expired", "valid", "expired"],
        )

    def browse_all(self, *mandates):
        return self.env["account.banking.mandate"].browse([m.id for m in mandates])

    def test_which_mandate_an_invoice_gets(self):
        customer = self.customers[0]
        once = self.mandate(type="oneoff")
        self.assertEqual(customer.valid_mandate_id, once)
        steady = self.mandate()
        customer.invalidate_recordset(["valid_mandate_id"])
        self.assertEqual(customer.valid_mandate_id, steady)
        steady.pan_end_date = self.today - timedelta(1)
        customer.invalidate_recordset(["valid_mandate_id"])
        self.assertEqual(customer.valid_mandate_id, once)
        once.cancel()
        customer.invalidate_recordset(["valid_mandate_id"])
        self.assertFalse(customer.valid_mandate_id)

    def test_copy_is_not_signed(self):
        mandate = self.mandate(last_debit_date=self.today, scan=b"QQ==")
        copy = mandate.copy()
        self.assertEqual(copy.state, "draft")
        for name in ("signature_date", "scan", "last_debit_date", "pan_collected"):
            self.assertFalse(copy[name], name)
        self.assertNotEqual(
            copy.unique_mandate_reference, mandate.unique_mandate_reference
        )

    def test_what_the_customer_signed_stays(self):
        mandate = self.mandate()
        mandate.unique_mandate_reference = "NEW"
        mandate.pan_collected = True
        for vals in (
            {"unique_mandate_reference": "OTHER"},
            {"format": "sepa_b2b"},
            {"type": "oneoff"},
            {"partner_id": self.customers[1].id, "partner_bank_id": False},
        ):
            with self.assertRaisesRegex(UserError, "new mandate"):
                mandate.write(vals)
        mandate.write({"unique_mandate_reference": "NEW", "format": "sepa_core"})
        with self.assertRaisesRegex(UserError, "Revoke it"):
            mandate.unlink()
        self.mandate(validate=False).unlink()

    def test_other_bank_account(self):
        new = self.account(self.customers[0], "NL02ABNA0123456789")
        unused, used = self.mandate(), self.mandate(pan_collected=True)
        (unused | used).partner_bank_id = new
        self.assertFalse(unused.pan_account_changed)
        self.assertTrue(used.pan_account_changed)
        with self.assertRaises(ValidationError):
            used.partner_bank_id = self.customers[1].bank_ids

    # Who -----------------------------------------------------------------------

    def test_rights(self):
        mandate = self.mandate()
        reader = self.make_user("dd_reader", "account.group_account_readonly")
        self.assertEqual(
            mandate.with_user(reader).partner_bank_id.sanitized_acc_number, IBANS[0]
        )
        with (
            self.assertRaises(UserError),
            mute_logger("odoo.addons.base.models.ir_rule"),
        ):
            mandate.with_user(reader).cancel()
        mandate.with_user(self.bookkeeper).cancel()
        self.assertEqual(mandate.state, "cancel")

    def test_another_company_cannot_change_it(self):
        mandate = self.mandate()
        other = self.env["res.company"].create({"name": "Other"})
        outsider = self.make_user("dd_outsider", "account.group_account_manager", other)
        with (
            self.assertRaises(UserError),
            mute_logger("odoo.addons.base.models.ir_rule"),
        ):
            mandate.with_user(outsider).write({"pan_end_date": self.today})
