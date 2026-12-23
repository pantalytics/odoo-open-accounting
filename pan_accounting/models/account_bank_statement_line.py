# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import models
from odoo.tools import SQL, float_compare

# So many letters and digits, or it is not an invoice number or a part of one
MIN_PART = 4


class AccountBankStatementLine(models.Model):
    _inherit = "account.bank.statement.line"

    def _recompute_suspense_line(self, data, *args, **kwargs):
        """Two repairs of what OCA does when the user picks and drops items.

        Dropping an invoice in a foreign currency left its exchange difference behind.
        And a customer who pays more than the invoice: the rest goes to the customer's
        account, but Reconcile was switched off. That is for a rest without an account."""
        picked = {i for line in data for i in line.get("counterpart_line_ids") or ()}
        data = [
            line
            for line in data
            if not line.get("is_exchange_counterpart")
            or line.get("original_exchange_line_id") in picked
        ]
        res = super()._recompute_suspense_line(data, *args, **kwargs)
        suspense = self.journal_id.suspense_account_id.id
        if not res["can_reconcile"] and res["data"]:
            res["can_reconcile"] = all(
                line["account_id"][0] and line["account_id"][0] != suspense
                for line in res["data"]
            )
        return res

    def _do_auto_reconcile_invoices_query(self):
        """An invoice is matched, and at the import also booked, only when the bank's text
        is about that invoice.

        OCA takes any open invoice of which the number, the payment reference or the
        label *contains* the bank's text. A bank that sends no text sends "/", and that is
        in every invoice number: with one open invoice any receipt paid it. And "Invoice
        INV/2026/00012, thanks" was matched with nothing. Here:
        - the text is the number or the reference, spaces and signs aside
        - or it has the whole number in it, and pays that invoice in full or in part
        - or it is a part of the number, and pays exactly what is open"""
        query = super()._do_auto_reconcile_invoices_query()
        oca = [clause for clause in query._where_clauses if "ILIKE" in clause.code]
        if len(oca) != 1:
            raise NotImplementedError("account_reconcile_oca matches in another way")
        label = SQL.identifier(self._table, "payment_ref")
        texts = [
            SQL.identifier(table, column)
            for table, column in (
                ("account_move", "payment_reference"),
                ("account_move", "name"),
                ("account_move_line", "ref"),
            )
        ]

        def plain(text):
            return SQL("regexp_replace(lower(%s), '[^[:alnum:]]', '', 'g')", text)

        def pays(whole):
            """The same currency and direction, and not more than what is open"""
            return SQL(
                """EXISTS (
                    SELECT 1 FROM account_bank_statement_line st
                      JOIN account_journal j ON j.id = st.journal_id
                      JOIN res_company c ON c.id = st.company_id
                     WHERE st.id = %(line)s
                       AND COALESCE(st.foreign_currency_id, j.currency_id, c.currency_id)
                           = %(currency)s
                       AND abs(CASE WHEN st.foreign_currency_id IS NULL
                                    THEN st.amount ELSE st.amount_currency END)
                           %(compare)s abs(%(residual)s))""",
                line=SQL.identifier(self._table, "id"),
                currency=SQL.identifier("account_move_line", "currency_id"),
                residual=SQL.identifier(
                    "account_move_line", "amount_residual_currency"
                ),
                compare=SQL("=") if whole else SQL("<="),
            )

        def is_number(text):
            """Letters alone, or a few digits, are in the text by chance"""
            return SQL(
                "(length(%(text)s) >= %(min)s AND %(text)s ~ '[0-9]')",
                text=plain(text),
                min=MIN_PART,
            )

        ways = []
        for text in texts:
            ways.append(SQL("%s = %s", plain(label), plain(text)))
            # INV/2026/0001 also as "inv 2026 0001", and not in INV/2026/00012
            pattern = SQL(
                "'(^|[^[:alnum:]])' || regexp_replace(lower(%s), '[^[:alnum:]]+', "
                "'[^[:alnum:]]*', 'g') || '($|[^[:alnum:]])'",
                text,
            )
            ways.append(
                SQL(
                    "(%s AND lower(%s) ~ (%s) AND %s)",
                    is_number(text),
                    label,
                    pattern,
                    pays(whole=False),
                )
            )
            ways.append(
                SQL(
                    "(%s AND strpos(%s, %s) > 0 AND %s)",
                    is_number(label),
                    plain(text),
                    plain(label),
                    pays(whole=True),
                )
            )
        query._where_clauses[query._where_clauses.index(oca[0])] = SQL(
            "(%s != '' AND (%s))", plain(label), SQL(" OR ").join(ways)
        )
        return query

    def _auto_reconcile(self):
        return super(
            AccountBankStatementLine, self.with_context(pan_auto_reconcile=True)
        )._auto_reconcile()

    def reconcile_bank_line(self):
        """At an import OCA looks up all matches first and books them after that. So when
        a customer paid an invoice twice, the second line was matched with an invoice that
        was paid by then, and the import of the whole file failed. That line now is
        matched again with what is open, or waits for the user."""
        if self.env.context.get("pan_auto_reconcile") and self._pan_is_outdated():
            self.clean_reconcile()
            info = self.reconcile_data_info
            if not (info.get("counterparts") and info.get("can_reconcile")):
                return None
        return super().reconcile_bank_line()

    def _pan_is_outdated(self):
        """Is less open on an item than this line was going to pay?"""
        for vals in self.reconcile_data_info.get("data", []):
            items = self.env["account.move.line"].browse(
                vals.get("counterpart_line_ids") or []
            )
            if items and (
                any(items.mapped("reconciled"))
                or float_compare(
                    abs(vals["amount"]),
                    abs(sum(items.mapped("amount_residual"))),
                    precision_rounding=self.company_id.currency_id.rounding,
                )
                > 0
            ):
                return True
        return False

    def _reconcile_data_by_model(self, data, reconcile_model, reconcile_auxiliary_id):
        """The write-off of a rule is in the currency of the company. OCA converted it
        once more when the bank line has a foreign currency, so a part stayed over."""
        new_data, auxiliary_id = super()._reconcile_data_by_model(
            data, reconcile_model, reconcile_auxiliary_id
        )
        company_currency = self.company_id.currency_id
        currency = self._get_reconcile_currency()
        if currency == company_currency:
            return new_data, auxiliary_id
        known = [line for line in data if line["kind"] != "suspense"]
        total = sum(line["amount"] for line in known if line["kind"] == "liquidity")
        rate = (self.amount_currency or self.amount) / total if total else 0.0
        for line in new_data[len(known) :]:
            amount = line["balance"]
            line.update(
                amount=amount,
                debit=max(amount, 0.0),
                credit=max(-amount, 0.0),
                currency_amount=currency.round(amount * rate),
            )
        return new_data, auxiliary_id
