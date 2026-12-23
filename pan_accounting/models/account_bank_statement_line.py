# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import models
from odoo.tools import SQL, float_compare

# So many letters and digits, or it is not an invoice number or a part of one
MIN_PART = 4
# "december 2026", "week 50" and "Q4-2026" say when, not which invoice
DATE_WORDS = (
    "jan(uari|uary)?|feb(ruari|ruary)?|maart|mrt|mar(ch)?|apr(il)?|mei|may|juni?|june"
    "|juli?|july|aug(ustus|ust)?|sept?(ember)?|o[kc]t(ober)?|nov(ember)?|de[ck](ember)?"
    "|weeknummer|weeknr|weken|weeks?|wk|kwartaal|kwart|kw|quarter|q|jaar|year"
    "|maand|month|periode|period|dag|day|e|ste|de|st|nd|rd|th|t|m|tm|van|of|en|and"
    "|the|het|per|datum|date"
)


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
        """An invoice is matched only when the bank's text is about that invoice, and
        booked by itself only when there is no doubt.

        OCA takes any open invoice of which the number, the payment reference or the
        label *contains* the bank's text. A bank that sends no text sends "/", and that is
        in every invoice number: with one open invoice any receipt paid it. And "Invoice
        INV/2026/00012, thanks" was matched with nothing. Booked by itself is:
        - a text that is our own number, spaces and signs aside
        - a text with the number or the reference in it: what is open exactly, or a part
          of it when the contact of the line is the one of the invoice
        - a text that is the end of the number, for exactly what is open
        A reference without letters, or a date, is in many texts by chance. That needs the
        contact and the exact amount, also when it is all the text there is. What misses
        only the contact is a suggestion for the user (without pan_auto_reconcile)."""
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

        def pays(compare):
            """The same currency, and what is open or a part of it"""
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
                compare=compare,
            )

        def is_number(text):
            """Letters alone, or a few digits, are in the text by chance"""
            return SQL(
                "(length(%(text)s) >= %(min)s AND %(text)s ~ '[0-9]')",
                text=plain(text),
                min=MIN_PART,
            )

        def is_clear(text):
            """A number with letters in it that are not a date"""
            return SQL(
                "(%s AND regexp_replace(regexp_replace(lower(%s), '[^[:alpha:]]+', ' ', "
                "'g'), %s, '', 'g') ~ '[[:alpha:]]')",
                is_number(text),
                text,
                rf"\m({DATE_WORDS})\M",
            )

        exact, part = pays(SQL("=")), pays(SQL("<="))
        contact = SQL(
            "%s = %s",
            SQL.identifier(self._table, "partner_id"),
            SQL.identifier("account_move", "partner_id"),
        )
        # "00012", and not a year or a date
        clear_end = SQL("(%s OR %s ~ '[0-9]{5,}[^0-9]*$')", is_clear(label), label)
        matched, certain = [], []
        for text in texts:
            same = SQL("%s = %s", plain(label), plain(text))
            # INV/2026/0001 also as "inv 2026 0001", and not in INV/2026/00012
            inside = SQL(
                "(%s AND lower(%s) ~ ('(^|[^[:alnum:]])' || regexp_replace(lower(%s), "
                "'[^[:alnum:]]+', '[^[:alnum:]]*', 'g') || '($|[^[:alnum:]])'))",
                is_number(text),
                label,
                text,
            )
            end = SQL(
                "(%(number)s AND right(%(text)s, length(%(label)s)) = %(label)s)",
                number=is_number(label),
                text=plain(text),
                label=plain(label),
            )
            clear = is_clear(text)
            matched += [
                SQL("(%s AND %s)", same, clear),
                SQL("(%s AND %s AND %s)", inside, clear, part),
                SQL("((%s OR %s OR %s) AND %s)", same, inside, end, exact),
            ]
            certain += [
                SQL("(%s AND %s AND (%s OR %s))", same, clear, exact, contact),
                SQL("(%s AND %s AND %s)", inside, clear, exact),
                SQL("(%s AND %s AND %s AND %s)", inside, clear, contact, part),
                SQL("(%s AND %s AND %s AND %s)", end, clear, clear_end, exact),
                SQL("((%s OR %s) AND %s AND %s)", same, inside, contact, exact),
            ]
        # Nobody else uses our own number, so any amount with it is for that invoice
        own = SQL.identifier("account_move", "name")
        certain.append(SQL("(%s = %s AND %s)", plain(label), plain(own), is_clear(own)))
        query._where_clauses[query._where_clauses.index(oca[0])] = SQL(
            "(%s != '' AND (%s))", plain(label), SQL(" OR ").join(matched)
        )
        if self.env.context.get("pan_auto_reconcile"):
            query.having = SQL(
                "%s AND bool_and(COALESCE(%s, FALSE))",
                query.having,
                SQL(" OR ").join(certain),
            )
        return query

    def _auto_reconcile(self):
        """What is not certain enough to book is ready for the user to validate"""
        result = super(
            AccountBankStatementLine, self.with_context(pan_auto_reconcile=True)
        )._auto_reconcile()
        waiting = self.filtered(
            lambda line: (
                not line.is_reconciled
                and not line.reconcile_data_info.get("counterparts")
            )
        )
        waiting._do_auto_reconcile_invoices()
        return result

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
