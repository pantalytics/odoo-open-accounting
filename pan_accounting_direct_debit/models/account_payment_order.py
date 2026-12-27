# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from collections import defaultdict
from datetime import timedelta

from lxml import etree

from odoo import fields, models
from odoo.exceptions import UserError
from odoo.tools import SQL, frozendict

from .account_payment_method_line import bank_day


class AccountPaymentLot(models.Model):
    _inherit = "account.payment.lot"

    sequence_type = fields.Selection(
        selection_add=[("FRST", "First")], ondelete={"FRST": "set null"}
    )


class AccountPaymentOrder(models.Model):
    _inherit = "account.payment.order"

    pan_mandates_before = fields.Json(copy=False)

    def _pan_collections(self):
        return self.filtered(
            lambda order: order.payment_method_id.code == "sepa_direct_debit"
        )

    def _pan_lock(self, *states):
        """Nobody else is changing these orders or their invoices now: the second of two
        at once is told to start again, and then sees what the first one did. And a button
        on an old screen does nothing."""
        self.flush_recordset()
        items = self.payment_line_ids.move_line_id
        for records in (self, items.move_id.sorted("id")):
            if records:
                self.env.cr.execute(
                    SQL(
                        "UPDATE %s SET write_date = write_date WHERE id IN %s",
                        SQL.identifier(records._table),
                        tuple(records.ids),
                    )
                )
        self.invalidate_recordset(["state"])
        labels = dict(self._fields["state"]._description_selection(self.env))
        for order in self:
            if order.state not in states:
                raise UserError(
                    self.env._(
                        "Order %(order)s is in status %(state)s already. Reload the page.",
                        order=order.name,
                        state=labels[order.state],
                    )
                )

    def _pan_raise(self, errors):
        if errors := dict.fromkeys(errors):
            raise UserError("\n".join(errors))

    # Confirm -------------------------------------------------------------------

    def draft2open(self):
        ours = self._pan_collections()
        if self - ours:
            super(AccountPaymentOrder, self - ours).draft2open()
        for order in ours:
            order._pan_lock("draft")
            order.payment_method_line_id._pan_ready_to_collect()
            dates = order._pan_plan()
            for line in order.payment_line_ids:
                line.date = dates[line.id]
            order._pan_raise(
                error
                for line in order.payment_line_ids
                for error in line._pan_collection_errors()
            )
            super(
                AccountPaymentOrder, order.with_context(pan_dates=frozendict(dates))
            ).draft2open()
        return None

    def _pan_plan(self):
        """{line id: day}. A credit note goes with invoices of the same customer: on its
        own day the bank would have to pay out."""
        self.ensure_one()
        lines = self.payment_line_ids
        credits = lines.filtered(lambda ln: ln.amount_currency < 0)
        dates, open_on = {}, defaultdict(lambda: defaultdict(float))
        for line in lines - credits:
            dates[line.id] = line._pan_asked_date()
            open_on[line.partner_id][dates[line.id], line.mandate_id] += (
                line.amount_currency
            )
        for line in credits.sorted("amount_currency"):
            days = open_on[line.partner_id]
            if not days:
                dates[line.id] = line._pan_asked_date()
                continue
            fits = [
                key
                for key, amount in days.items()
                if line.currency_id.compare_amounts(amount, -line.amount_currency) > 0
            ]
            key = min(
                fits or [max(days, key=lambda k: days[k])],
                key=lambda k: (k[1] != line.mandate_id, k[0], k[1].id),
            )
            days[key] += line.amount_currency
            dates[line.id], mandate = key
            if line.mandate_id != mandate:
                line.mandate_id = mandate
        return dates

    # The file ------------------------------------------------------------------

    def open2generated(self):
        ours = self._pan_collections()
        if ours:
            ours._pan_lock("open")
            tomorrow = bank_day(fields.Date.context_today(self) + timedelta(days=1))
            errors = [
                error
                for line in ours.payment_line_ids
                for error in line._pan_collection_errors()
            ]
            if any(line.date < tomorrow for line in ours.payment_line_ids):
                errors.append(
                    self.env._(
                        "It is too late for the collection date of order %s. Cancel it, "
                        "set it back to draft and confirm it again for a new date.",
                        ", ".join(ours.mapped("name")),
                    )
                )
            self._pan_raise(errors)
        return super().open2generated()

    def generate_payment_file(self):
        """OCA has nothing for a mandate whose customer moved to another bank account.
        The bank refuses a collection from an account it does not know with it."""
        data, extension = super().generate_payment_file()
        if not self._pan_collections():
            return data, extension
        changed = {
            payment.memo
            for payment in self.payment_ids
            if payment.payment_line_ids.mandate_id.pan_account_changed
        }
        if not changed:
            return data, extension
        root = etree.fromstring(data)
        for node in root.iterfind(".//{*}DrctDbtTxInf"):
            info = node.find("{*}DrctDbtTx/{*}MndtRltdInf")
            if (
                node.findtext("{*}PmtId/{*}EndToEndId") not in changed
                or info.find("{*}AmdmntInd") is not None
            ):
                continue
            space = etree.QName(info).namespace

            def add(parent, tag, text=None, space=space):
                child = etree.SubElement(parent, f"{{{space}}}{tag}")
                child.text = text
                return child

            add(info, "AmdmntInd", "true")
            old = add(add(info, "AmdmntInfDtls"), "OrgnlDbtrAcct")
            # Same mandate, new debtor account
            add(add(add(old, "Id"), "Othr"), "Id", "SMNDA")
        etree.indent(root)
        data = etree.tostring(root, encoding="UTF-8", xml_declaration=True)
        self._validate_xml(
            data, {"pain_xsd_file": self.payment_method_id._get_xsd_file_path()}
        )
        return data, extension

    # At the bank ---------------------------------------------------------------

    def generated2uploaded(self):
        ours = self._pan_collections()
        if ours:
            ours._pan_lock("generated")
            for order in ours:
                order.pan_mandates_before = {
                    str(mandate.id): mandate._pan_memory()
                    for mandate in order.payment_line_ids.mandate_id
                }
        result = super().generated2uploaded()
        for order in ours:
            days = {}
            for line in order.payment_line_ids:
                days[line.mandate_id] = max(
                    line.date, days.get(line.mandate_id, line.date)
                )
            for mandate, day in days.items():
                mandate.write(
                    {
                        # OCA has the day that the file was made
                        "last_debit_date": day,
                        "pan_collected": True,
                        "pan_account_changed": False,
                    }
                )
        return result

    def action_cancel(self):
        ours = self._pan_collections()
        if ours:
            ours._pan_lock("draft", "open", "generated", "uploaded")
        for order in ours:
            if order.payment_ids.pan_return_id:
                raise UserError(
                    self.env._(
                        "The bank returned collections of order %s. Cancel those returns "
                        "first.",
                        order.name,
                    )
                )
            items = order.payment_ids._pan_outstanding_items()
            if items.matched_debit_ids or items.matched_credit_ids:
                raise UserError(
                    self.env._(
                        "Order %s is matched with the bank statement. Undo that first.",
                        order.name,
                    )
                )
        uploaded = ours.filtered(lambda order: order.state == "uploaded")
        result = super().action_cancel()
        uploaded._pan_mandates_back(self.env["account.banking.mandate"])
        return result

    def _pan_mandates_back(self, only):
        """These did not happen, so the mandates are as they were. Not one that was used
        again since."""
        for order in self:
            for mandate_id, memory in (order.pan_mandates_before or {}).items():
                mandate = self.env["account.banking.mandate"].browse(int(mandate_id))
                mandate = mandate.exists()
                if not mandate or (only and mandate not in only):
                    continue
                days = order.payment_line_ids.filtered(
                    lambda ln, mandate=mandate: ln.mandate_id == mandate
                ).mapped("date")
                if days and mandate.last_debit_date != max(days):
                    continue
                memory = dict(memory)
                if mandate.state != "expired":
                    memory.pop("state")
                if mandate.pan_account_changed:
                    memory.pop("pan_account_changed")
                mandate.write(memory)
