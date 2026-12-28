# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""What the checks of a closing look at. Each one answers with the records it is about, so
that the button next to it opens them. They read across the branches of the company, also
the ones this user has not selected: a closing that is silent about a branch is wrong."""

from collections import defaultdict
from datetime import date, timedelta

from odoo import fields, models
from odoo.exceptions import UserError
from odoo.tools import SQL, format_date

OVERDUE_DAYS = 60


class PanClosing(models.Model):
    _inherit = "pan.closing"

    # --- Entries ----------------------------------------------------------------------

    def _pan_check_draft(self, family):
        moves = (
            self.env["account.move"]
            .sudo()
            .search(
                [
                    ("company_id", "in", family.ids),
                    ("state", "=", "draft"),
                    ("date", "<=", self.date_to),
                ]
            )
        )
        return self._pan_found(
            moves.ids,
            self.env._("Draft entries: %s", len(moves)),
            name=self.env._("Draft Entries"),
        )

    def _pan_check_sequence(self, family):
        """A number that is not there, before an entry of this period. A draft or a
        cancelled entry that has the number is there."""
        self.env.flush_all()
        rows = self._pan_sql(
            """WITH used AS (
                      SELECT DISTINCT journal_id, sequence_prefix FROM account_move
                       WHERE company_id IN %(companies)s AND sequence_number > 0
                         AND date BETWEEN %(start)s AND %(end)s)
               SELECT id, name, number - before - 1 FROM (
                      SELECT m.id, m.name, m.date, m.sequence_number AS number,
                             LAG(m.sequence_number) OVER (
                                 PARTITION BY m.journal_id, m.sequence_prefix
                                 ORDER BY m.sequence_number) AS before
                        FROM account_move m
                        JOIN used USING (journal_id, sequence_prefix)
                       WHERE m.sequence_number > 0 AND COALESCE(m.name, '/') != '/'
                    ) numbers
                WHERE number > before + 1 AND date BETWEEN %(start)s AND %(end)s
             ORDER BY id""",
            companies=family._ids,
            start=self.date_from,
            end=self.date_to,
        )
        return self._pan_found(
            [row[0] for row in rows],
            self.env._(
                "Missing numbers: %(count)s, before %(entries)s",
                count=sum(row[2] for row in rows),
                entries=self._pan_names(row[1] for row in rows),
            ),
            name=self.env._("Entries after a Missing Number"),
        )

    def _pan_names(self, names):
        names = list(dict.fromkeys(names))
        return ", ".join(names[:3]) + (", ..." if len(names) > 3 else "")

    # --- Bank -------------------------------------------------------------------------

    def _pan_check_bank_unmatched(self, family):
        lines = (
            self.env["account.bank.statement.line"]
            .sudo()
            .search(
                [
                    ("company_id", "in", family.ids),
                    ("is_reconciled", "=", False),
                    ("state", "!=", "cancel"),
                    ("date", "<=", self.date_to),
                ]
            )
        )
        return self._pan_found(
            lines.ids,
            self.env._("Bank transactions: %s", len(lines)),
            model=lines._name,
            name=self.env._("Unmatched Bank Transactions"),
            view_mode="kanban,list",
            views=[
                (
                    self.env.ref(
                        "account_reconcile_oca.bank_statement_line_reconcile_view"
                    ).id,
                    "kanban",
                ),
                (
                    self.env.ref(
                        "account_statement_base.account_bank_statement_line_tree"
                    ).id,
                    "list",
                ),
            ],
            context={
                "view_ref": "account_reconcile_oca.bank_statement_line_form_reconcile_view"
            },
        )

    def _pan_check_bank_balance(self, family):
        """The books against the closing balance of the last statement, with what came
        after it. In the currency of the bank account."""
        self.env.flush_all()
        off, texts = [], []
        journals = (
            self.env["account.journal"]
            .sudo()
            .with_context(active_test=False)
            .search(
                [
                    ("company_id", "in", family.ids),
                    ("type", "in", ("bank", "credit", "cash")),
                    ("default_account_id", "!=", False),
                ]
            )
        )
        for journal in journals:
            own = journal.company_id.currency_id
            currency = journal.currency_id or own
            foreign = currency != own
            [(moved, books)] = self._pan_sql(
                """SELECT COUNT(*), COALESCE(SUM(%(column)s), 0) FROM account_move_line
                    WHERE account_id = %(account)s AND parent_state = 'posted'
                      AND company_id IN %(companies)s AND date <= %(day)s""",
                column=SQL("amount_currency" if foreign else "balance"),
                account=journal.default_account_id.id,
                companies=family._ids,
                day=self.date_to,
            )
            if not moved:
                continue
            rows = self._pan_sql(
                """SELECT s.date, s.balance_end_real,
                          (SELECT COALESCE(SUM(l.amount), 0)
                             FROM account_bank_statement_line l
                             JOIN account_move m ON m.id = l.move_id
                            WHERE l.journal_id = s.journal_id AND m.state = 'posted'
                              AND m.date <= %(day)s AND l.internal_index > (
                                  SELECT MAX(internal_index)
                                    FROM account_bank_statement_line
                                   WHERE statement_id = s.id)),
                          s.is_complete
                     FROM account_bank_statement s
                    WHERE s.journal_id = %(journal)s AND s.date <= %(day)s
                      AND s.first_line_index IS NOT NULL
                 ORDER BY s.first_line_index DESC LIMIT 1""",
                journal=journal.id,
                day=self.date_to,
            )
            if not rows:
                if journal.type != "cash":
                    off.append(journal.id)
                    texts.append(self.env._("%s has no statement", journal.name))
                continue
            [(day, end, after, _complete)] = rows
            if currency.compare_amounts(books, end + after):
                off.append(journal.id)
                texts.append(
                    self.env._(
                        "%(journal)s: %(books)s in the books, %(bank)s at the bank "
                        "(statement of %(day)s)",
                        journal=journal.name,
                        books=currency.format(books),
                        bank=currency.format(end + after),
                        day=format_date(self.env, day),
                    )
                )
        return self._pan_found(
            off,
            "; ".join(texts),
            model="account.bank.statement",
            name=self.env._("Bank Statements"),
            domain=[("journal_id", "in", off)],
        )

    def _pan_check_outstanding(self, family):
        payments = (
            self.env["account.payment"]
            .sudo()
            .search(
                [
                    ("company_id", "in", family.ids),
                    ("state", "in", ("in_process", "paid")),
                    ("is_matched", "=", False),
                    ("date", "<=", self.date_to),
                ]
            )
        )
        return self._pan_found(
            payments.ids,
            self.env._("Payments not matched with the bank: %s", len(payments)),
            model=payments._name,
            name=self.env._("Outstanding Payments"),
        )

    # --- Receivables and payables -------------------------------------------------------

    def _pan_type(self, *types):
        return SQL("a.account_type IN %s", types)

    def _pan_items(self, family, *types):
        return self.env["account.move.line"]._pan_open_items(
            family, self.date_to, self._pan_type(*types)
        )

    def _pan_zero(self, amount):
        return self.company_id.currency_id.is_zero(amount)

    def _pan_found_items(self, items, text, name, count=None):
        found = self._pan_found(
            [item["id"] for item in items],
            text,
            sum(item["open"] for item in items),
            model="account.move.line",
            name=name,
        )
        if count is not None:
            found["count"] = count
        return found

    def _pan_ledger(self, family, kind):
        """What is open per contact against the balance of the accounts per contact. They
        part when a payment of one contact is matched with an invoice of another."""
        items = self._pan_items(family, kind)
        partners = (
            self.env["res.partner"]
            .sudo()
            .browse({item["partner_id"] for item in items if item["partner_id"]})
        )
        head = {partner.id: partner.commercial_partner_id.id for partner in partners}
        ledger, account = defaultdict(float), defaultdict(float)
        for item in items:
            partner = head.get(item["partner_id"])
            ledger[partner] += item["open"]
            account[partner] += item["balance"]
        off = [key for key in ledger if not self._pan_zero(ledger[key] - account[key])]
        names = self.env["res.partner"].sudo().browse(filter(None, off))
        total = sum(ledger.values()) - sum(account.values())
        texts = []
        if not self._pan_zero(total):
            texts.append(
                self.env._("Ledger and accounts differ %s", self._pan_money(total))
            )
        if off:
            texts.append(
                self.env._(
                    "Not equal for %s", self._pan_names(names.mapped("display_name"))
                )
            )
        found = self._pan_found_items(
            [item for item in items if head.get(item["partner_id"]) in off],
            ", ".join(texts),
            self.env._("Ledger and Accounts"),
            count=len(off),
        )
        found["amount"] = sum(abs(ledger[key] - account[key]) for key in off)
        return found

    def _pan_check_receivable_ledger(self, family):
        return self._pan_ledger(family, "asset_receivable")

    def _pan_check_payable_ledger(self, family):
        return self._pan_ledger(family, "liability_payable")

    def _pan_check_no_partner(self, family):
        """On the accounts of a tax group it is the tax office, contact or not"""
        groups = (
            self.env["account.tax.group"]
            .sudo()
            .search([("company_id", "in", family.sudo().parent_ids.ids)])
        )
        taxes = groups.tax_payable_account_id | groups.tax_receivable_account_id
        items = [
            item
            for item in self._pan_items(family, "asset_receivable", "liability_payable")
            if not item["partner_id"]
            and item["account_id"] not in taxes.ids
            and not self._pan_zero(item["open"])
        ]
        return self._pan_found_items(
            items,
            self.env._("Open items without a contact: %s", len(items)),
            self.env._("Items without a Contact"),
        )

    def _pan_negative(self, family, kind, sign):
        per_partner = defaultdict(list)
        for item in self._pan_items(family, kind):
            if not self._pan_zero(item["open"]):
                per_partner[item["partner_id"]].append(item)
        off = [
            items
            for items in per_partner.values()
            if sign * sum(item["open"] for item in items) < 0
            and not self._pan_zero(sum(item["open"] for item in items))
        ]
        return self._pan_found_items(
            [item for items in off for item in items],
            self.env._("Contacts: %s", len(off)),
            self.env._("Negative Balances"),
            count=len(off),
        )

    def _pan_check_negative_receivable(self, family):
        return self._pan_negative(family, "asset_receivable", 1)

    def _pan_check_negative_payable(self, family):
        return self._pan_negative(family, "liability_payable", -1)

    def _pan_overdue(self, family, kind, sign):
        limit = self.date_to - timedelta(days=OVERDUE_DAYS)
        items = [
            item
            for item in self._pan_items(family, kind)
            if item["date_due"] < limit
            and sign * item["open"] > 0
            and not self._pan_zero(item["open"])
        ]
        return self._pan_found_items(
            items,
            self.env._(
                "Items: %(count)s, the oldest due %(day)s",
                count=len(items),
                day=format_date(
                    self.env, min((i["date_due"] for i in items), default=limit)
                ),
            ),
            self.env._("Overdue"),
        )

    def _pan_check_overdue_receivable(self, family):
        return self._pan_overdue(family, "asset_receivable", 1)

    def _pan_check_overdue_payable(self, family):
        return self._pan_overdue(family, "liability_payable", -1)

    # --- Accounts that have to be empty -------------------------------------------------

    def _pan_check_suspense(self, family):
        self.env.flush_all()
        journals = (
            self.env["account.journal"]
            .sudo()
            .with_context(active_test=False)
            .search([("company_id", "in", family.ids)])
        )
        accounts = (
            journals.suspense_account_id
            | family.account_journal_suspense_account_id
            | family.transfer_account_id
        )
        rows = self._pan_sql(
            """SELECT account_id, SUM(balance) FROM account_move_line
                WHERE account_id IN %(accounts)s AND company_id IN %(companies)s
                  AND parent_state = 'posted' AND date <= %(day)s
             GROUP BY account_id HAVING SUM(balance) != 0 ORDER BY account_id""",
            accounts=accounts._ids or (0,),
            companies=family._ids,
            day=self.date_to,
        )
        rows = [row for row in rows if not self._pan_zero(row[1])]
        off = accounts.with_company(self.company_id).browse([row[0] for row in rows])
        found = self._pan_found(
            off.ids,
            ", ".join(
                f"{account.display_name} {self._pan_money(row[1])}"
                for account, row in zip(off, rows, strict=True)
            ),
            sum(row[1] for row in rows),
            model="account.move.line",
            name=self.env._("Suspense and Transfer Accounts"),
            domain=[
                ("account_id", "in", off.ids),
                ("parent_state", "=", "posted"),
                ("date", "<=", self.date_to),
                ("company_id", "in", family.ids),
            ],
        )
        found["key"] = rows
        return found

    # --- What is spread over time -------------------------------------------------------

    def _pan_undone(self, moves):
        """Of these entries, the ones that somebody reversed by hand up to the end of this
        period. What made them does not know, and still counts them as posted."""
        return moves.filtered(
            lambda move: (
                move.state == "posted"
                and any(
                    reversal.state == "posted" and reversal.date <= self.date_to
                    for reversal in move.reversal_move_ids
                )
                and move._pan_is_reversed()
            )
        )

    def _pan_with_undone(self, waiting, text, undone):
        """The text for both, each only when it is there"""
        texts = [text] if waiting else []
        if undone:
            texts.append(self.env._("Entries reversed by hand: %s", len(undone)))
        return "; ".join(texts)

    def _pan_check_deferral(self, family):
        """An app that is not a dependency: installed or not"""
        if "pan.deferral.line" not in self.env:
            return None
        Line = self.env["pan.deferral.line"].sudo()
        lines = Line.search(
            [
                ("company_id", "in", family.ids),
                ("date", "<=", self.date_to),
                ("move_id.state", "=", "draft"),
            ]
        )
        # An invoice that is taken back has no lines anymore. Of the entry that took the
        # amount out of the profit and loss all lines are about, of the others their own.
        Move = self.env["account.move"].sudo()
        entries = self._pan_undone(
            Move.search(
                [
                    ("pan_deferral_origin_id", "!=", False),
                    ("pan_deferral_origin_id.pan_deferral_cutoff", "=", False),
                    ("company_id", "in", family.ids),
                    ("date", "<=", self.date_to),
                    ("reversal_move_ids", "!=", False),
                ]
            )
        )
        undone = Line.search([("move_id", "in", entries.ids)])
        first = entries - undone.move_id
        undone |= Line.search(
            [("origin_move_id", "in", first.pan_deferral_origin_id.ids)]
        )
        # Grouped per month: what is about later months has to be in the entry of this one
        Cutoff = self.env["pan.deferral.cutoff"].sudo()
        for company in family:
            rows = Cutoff._pan_rows(company, self.date_to)
            cutoffs = Move.search(
                [
                    ("pan_deferral_cutoff", "=", True),
                    ("company_id", "=", company.id),
                    ("date", "=", self.date_to),
                    ("state", "=", "posted"),
                ]
            )
            # The entry of the next day that brings it back is not one by hand
            if rows and not cutoffs.filtered(
                lambda move: (
                    not any(
                        other.state == "posted" and not other._pan_is_reversed()
                        for other in move.reversal_move_ids
                        - move.pan_deferral_entry_ids
                    )
                )
            ):
                lines |= rows
        return self._pan_found(
            (lines | undone).ids,
            self._pan_with_undone(
                lines,
                self.env._("Deferrals without a posted entry: %s", len(lines)),
                entries,
            ),
            sum((lines | undone).mapped("amount")),
            model=lines._name,
            name=self.env._("Deferrals"),
        )

    def _pan_check_depreciation(self, family):
        lines = (
            self.env["account.asset.line"]
            .sudo()
            .search(
                [
                    ("company_id", "in", family.ids),
                    ("type", "=", "depreciate"),
                    ("init_entry", "=", False),
                    ("line_date", "<=", self.date_to),
                    ("asset_id.state", "=", "open"),
                    "|",
                    ("move_check", "=", False),
                    ("move_id.state", "=", "draft"),
                ]
            )
        )
        lines = lines.filtered(lambda line: not self._pan_zero(line.amount))
        # Taken back on the asset, a line has no entry anymore
        undone = lines.search(
            [
                ("company_id", "in", family.ids),
                ("type", "=", "depreciate"),
                ("line_date", "<=", self.date_to),
                ("move_id.reversal_move_ids", "!=", False),
            ]
        )
        entries = self._pan_undone(undone.move_id)
        undone = undone.filtered(lambda line: line.move_id in entries)
        return self._pan_found(
            (lines | undone).asset_id.ids,
            self._pan_with_undone(
                lines,
                self.env._(
                    "Lines not posted: %(lines)s, assets: %(assets)s",
                    lines=len(lines),
                    assets=len(lines.asset_id),
                ),
                entries,
            ),
            sum((lines | undone).mapped("amount")),
            model="account.asset",
            name=self.env._("Assets"),
        )

    def _pan_check_asset_draft(self, family):
        assets = (
            self.env["account.asset"]
            .sudo()
            .search(
                [
                    ("company_id", "in", family.ids),
                    ("state", "=", "draft"),
                    ("date_start", "<=", self.date_to),
                ]
            )
        )
        return self._pan_found(
            assets.ids,
            self.env._("Draft assets: %s", len(assets)),
            sum(assets.mapped("purchase_value")),
            model=assets._name,
            name=self.env._("Assets"),
        )

    def _pan_check_loan(self, family):
        if "pan.loan.line" not in self.env:
            return None
        lines = (
            self.env["pan.loan.line"]
            .sudo()
            .search(
                [
                    ("company_id", "in", family.ids),
                    ("loan_state", "=", "running"),
                    ("date", "<=", self.date_to),
                ]
            )
        )
        lines = lines.filtered(
            lambda line: (
                not line.is_booked
                and (
                    not line.loan_id.entries_from
                    or line.date >= line.loan_id.entries_from
                )
            )
        )
        return self._pan_found(
            lines.loan_id.ids,
            self.env._("Payments without a posted entry: %s", len(lines)),
            sum(lines.mapped("payment")),
            model="pan.loan",
            name=self.env._("Loans"),
        )

    def _pan_check_currency(self, family):
        if "pan.revaluation" not in self.env:
            return self._pan_foreign(family)
        root = self.company_id
        Report = (
            self.env["pan.revaluation"]
            .sudo()
            .with_company(root)
            .with_context(allowed_company_ids=family.ids)
        )
        report = Report.new({"company_id": root.id, "date": self.date_to})
        action = {
            "type": "ir.actions.act_window",
            "name": self.env._("Unrealized Currency Gains/Losses"),
            "res_model": Report._name,
            "view_mode": "form",
            "views": [[False, "form"]],
            "context": {
                "default_date": fields.Date.to_string(self.date_to),
                "default_company_id": root.id,
            },
        }
        try:
            rows = [row for row, _parts in report._pan_rows()]
        except UserError as error:
            return {"count": 1, "text": str(error), "action": action}
        found = {"count": 0, "text": "", "action": action}
        unknown = [row for row in rows if not row["rate"] and not row["excluded"]]
        if unknown:
            names = self.env["res.currency"].browse(
                {row["currency_id"] for row in unknown}
            )
            return {
                **found,
                "count": len(unknown),
                "text": self.env._("No rate for %s", ", ".join(names.mapped("name"))),
            }
        # The report says what the difference is, booked or not
        left = defaultdict(float)
        for row in rows:
            left[row["account_id"]] += row["difference"]
        done = report._pan_done(family).filtered(lambda move: move.state == "posted")
        for item in done.line_ids:
            if item.account_id.internal_group not in ("income", "expense"):
                left[item.account_id.id] -= item.balance
        left = {
            key: amount for key, amount in left.items() if not self._pan_zero(amount)
        }
        if left:
            total = sum(left.values())
            found.update(
                count=len(left),
                amount=total,
                key=sorted(left.items()),
                text=self.env._("%s not booked", self._pan_money(total)),
            )
        return found

    def _pan_foreign(self, family):
        """Without the app nobody calculates it: say that there is something"""
        items = self.env["account.move.line"]._pan_open_items(
            family,
            self.date_to,
            SQL(
                """a.account_type IN ('asset_receivable', 'liability_payable')
                   AND l.currency_id != l.company_currency_id"""
            ),
        )
        items = [item for item in items if not self._pan_zero(item["open"])]
        return self._pan_found_items(
            items,
            self.env._("Open items in a foreign currency: %s", len(items)),
            self.env._("Foreign Currency"),
        )

    # --- Year ---------------------------------------------------------------------------

    def _pan_check_allocation(self, family):
        """The result of the years before, less what was allocated up to now"""
        self.env.flush_all()
        start = self.company_id._pan_fiscal_year(self.date_to)["date_from"]
        [(left,)] = self._pan_sql(
            """SELECT COALESCE(SUM(l.balance), 0)
                 FROM account_move_line l JOIN account_account a ON a.id = l.account_id
                WHERE l.parent_state = 'posted' AND l.company_id IN %(companies)s
                  AND (l.date < %(start)s AND split_part(a.account_type, '_', 1)
                                              IN ('income', 'expense')
                       OR l.date <= %(end)s AND a.account_type = 'equity_unaffected')""",
            companies=family._ids,
            start=start,
            end=self.date_to,
        )
        off = not self._pan_zero(left)
        return {
            "count": int(off),
            "amount": -left,
            "text": self.env._("%s not allocated", self._pan_money(-left))
            if off
            else "",
            "action": {
                "type": "ir.actions.act_window",
                "name": self.env._("Result of Earlier Years"),
                "res_model": "account.move.line",
                "view_mode": "list,form",
                "views": [[False, "list"], [False, "form"]],
                "domain": [
                    ("parent_state", "=", "posted"),
                    ("company_id", "in", family.ids),
                    "|",
                    ("account_id.account_type", "=", "equity_unaffected"),
                    "&",
                    ("date", "<", start),
                    ("account_id.internal_group", "in", ("income", "expense")),
                ],
                "context": {"search_default_group_by_account": 1},
            },
        }

    # --- Returns and lock dates -----------------------------------------------------------

    def _pan_check_returns(self, family):
        """Every return of a period that ends in this one is filed"""
        rows = []
        for company in family:
            rows += company._pan_returns(self.date_from, self.date_to)
        if not rows and not any(company._pan_files_returns() for company in family):
            return None
        rows = [
            row
            for row in rows
            if row["state"] != "done"
            and self.date_from <= row["date_to"] <= self.date_to
        ]
        action = self.env["ir.actions.actions"]._for_xml_id(
            "pan_accounting_year_end.pan_return_due_action"
        )
        return {
            "count": len(rows),
            "key": [(row["name"], str(row["date_to"])) for row in rows],
            "text": self._pan_names(
                f"{row['name']} {format_date(self.env, row['date_to'])}" for row in rows
            ),
            "action": action,
        }

    def _pan_check_left_out(self, family):
        """Entries with VAT that are on no return, though the return of their period is
        posted"""
        if "l10n.nl.vat.statement" not in self.env:
            return None
        Statement = self.env["l10n.nl.vat.statement"].sudo()
        moves = self.env["account.move"].sudo()
        known = False
        for company in family:
            done = Statement.search(
                [
                    ("company_id", "=", company.id),
                    ("state", "in", ("posted", "final")),
                    ("to_date", ">=", self.date_from),
                    ("from_date", "<=", self.date_to),
                ]
            )
            known = known or bool(done)
            for statement in done:
                moves |= (
                    self.env["account.move.line"]
                    .sudo()
                    .search(statement._get_move_lines_domain())
                    .move_id
                )
                if hasattr(statement, "_pan_left_out"):
                    # Of a branch that is not on it
                    for items in statement._pan_left_out().values():
                        moves |= items.move_id
        if not known:
            return None
        return self._pan_found(
            moves.ids,
            self.env._("Entries on no return: %s", len(moves)),
            name=self.env._("Entries on No Return"),
        )

    def _pan_lock_dates(self):
        """(everything, taxes): the last locked day, also by a parent company"""
        parents = self.company_id.sudo().parent_ids
        books = max(
            company[name] or date.min
            for company in parents
            for name in ("fiscalyear_lock_date", "hard_lock_date")
        )
        taxes = max(company.tax_lock_date or date.min for company in parents)
        return books, max(books, taxes)

    def _pan_lock_found(self, day):
        off = day < self.date_to
        text = self.env._("Not set")
        if day > date.min:
            text = format_date(self.env, day)
        return {"count": int(off), "text": text}

    def _pan_check_tax_lock(self, family):
        return self._pan_lock_found(self._pan_lock_dates()[1])

    def _pan_check_lock(self, family):
        return self._pan_lock_found(self._pan_lock_dates()[0])
