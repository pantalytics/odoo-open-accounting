# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""What to look at before a return is closed. ``blocking`` stops it: such a return is
wrong, or Intervat does not take it. ``warnings`` are for the person to judge."""

from odoo import api, fields, models
from odoo.fields import Domain
from odoo.tools import SQL
from odoo.tools.misc import format_date, formatLang

from . import grids, intervat_rules


class VatReturn(models.Model):
    _inherit = "pan.l10n.be.vat.return"

    blocking = fields.Text(string="To Solve", compute="_compute_checks")
    warnings = fields.Text(string="To Check", compute="_compute_checks")
    open_when_closed = fields.Text(readonly=True, copy=False)

    @api.depends("line_ids.amount", "state", "include_earlier")
    @api.depends_context("lang")
    def _compute_checks(self):
        for record in self:
            blocking, warnings = [], []
            if record.state == "draft" and record.date_from and record.id:
                blocking = record._blocking()
                warnings = record._warnings()
            elif record.id and record._changed_after_closing()[0]:
                warnings = [self.env._("Entries of this return changed after closing.")]
            record.blocking = "\n".join(blocking)
            record.warnings = "\n".join(warnings)

    # Blocking ----------------------------------------------------------------

    def _blocking(self):
        self.ensure_one()
        if self._is_stale():
            # Whatever else there is to say is about other amounts
            return [self.env._("Entries changed. Press Update.")]
        messages, company = [], self.company_id
        if not intervat_rules.belgian_number(company.vat):
            messages.append(
                self.env._("%s has no valid Belgian VAT number.", company.display_name)
            )
        if self.currency_id.name != "EUR":
            messages.append(self.env._("The return is in euros only."))
        if self.date_to >= fields.Date.context_today(self):
            messages.append(self.env._("The period is not over yet."))
        later = self._closed_later()
        if later:
            messages.append(self.env._("Return %s is closed already.", later.name))
        open_before = self._other_returns().filtered(
            lambda r: r.state == "draft" and r.date_to < self.date_from
        )
        if open_before:
            messages.append(
                self.env._("Close or delete first: %s.", self._names(open_before))
            )
        if by_hand := self._closed_by_hand():
            messages.append(
                self.env._(
                    "The VAT is moved already by %s. Reset that to draft first.",
                    self._names(by_hand),
                )
            )
        if self.replaces_id and self._past_deadline():
            messages.append(self._too_late())
        amounts = self._amounts()
        negative = [code for code, amount in amounts.items() if amount < 0]
        if negative:
            messages.append(
                self.env._(
                    "The amount cannot be negative: %(amounts)s. Correct the entry, or put "
                    "the deduction on a credit note: %(entries)s.",
                    amounts=", ".join(
                        f"{code} {self._money(amounts[code])}" for code in negative
                    ),
                    entries=self._names(self._negative_moves(negative)),
                )
            )
        difference = self._closing_difference()
        if not self.currency_id.is_zero(difference):
            messages.append(
                self.env._(
                    "The VAT accounts and the grids differ by %(amount)s: %(entries)s.",
                    amount=self._money(difference),
                    entries=self._names(self._one_sided_moves()),
                )
            )
        return messages

    def _closed_by_hand(self):
        """From before this module came: Tax Closings, another app of this repository"""
        if "pan.tax.closing" not in self.env:
            return False
        return (
            self.env["pan.tax.closing"]
            .sudo()
            .search(
                [
                    ("company_id", "in", self.company_id._pan_be_vat_group().ids),
                    ("country_id.code", "=", "BE"),
                    ("state", "=", "posted"),
                    ("date_from", "<=", self.date_to),
                    ("date_to", ">=", self.date_from),
                ]
            )
        )

    def _one_sided_moves(self):
        """The entries of which the VAT and the grids are not the same amount"""
        per_move = {}
        Line = self.env["account.move.line"].sudo()
        domain = self._entries_domain()
        for move, balance in Line._read_group(
            domain & self._vat_items_domain(), ["move_id"], ["balance:sum"]
        ):
            per_move[move] = per_move.get(move, 0.0) + balance
        tags = self._tags()
        for move, tag, balance in Line._read_group(
            domain & Domain("tax_tag_ids", "in", list(tags)),
            ["move_id", "tax_tag_ids"],
            ["balance:sum"],
        ):
            if tag.id in tags and tags[tag.id].code in grids.TAX:
                per_move[move] = per_move.get(move, 0.0) - balance
        return (
            self.env["account.move"]
            .union(
                *(
                    m
                    for m, left in per_move.items()
                    if not self.currency_id.is_zero(left)
                )
            )
            .sudo(False)
        )

    # To judge ----------------------------------------------------------------

    def _warnings(self):
        self.ensure_one()
        messages = []
        messages += self._check_drafts()
        messages += self._check_earlier_returns()
        messages += self._check_earlier_entries()
        messages += self._check_without_grid()
        messages += self._check_customers_abroad()
        messages += self._check_rules()
        messages += self._check_file()
        messages += self._check_closing_date()
        messages += self._check_branches()
        return messages

    def _other_returns(self):
        """Of this company, in their last version"""
        return self.search(
            [
                ("company_id", "=", self.company_id.id),
                ("id", "not in", self._chain().ids),
                ("replaced_by_ids", "=", False),
            ],
            order="date_from",
        )

    def _money(self, amount):
        return formatLang(self.env, amount, currency_obj=self.currency_id)

    def _names(self, records):
        records = records.sudo()
        names = records[:10].mapped("display_name")
        return ", ".join(names) + (", ..." if records[10:] else "")

    def _check_drafts(self):
        drafts = (
            self.env["account.move"]
            .sudo()
            .search(
                self._days_domain()
                & Domain("company_id", "in", self.company_id._pan_be_vat_group().ids)
                & Domain("state", "=", "draft")
                & Domain("move_type", "!=", "entry")
                & Domain("invoice_date", "!=", False)
                & Domain("amount_total", "!=", 0),
                order="date, id",
            )
        )
        if not drafts:
            return []
        return [
            self.env._(
                "Draft invoices and bills of this period, not on the return: %s.",
                self._draft_names(drafts),
            )
        ]

    def _draft_names(self, drafts):
        """Drafts have no number: say whose they are, of which day and how much"""
        names = [
            f"{move.partner_id.display_name or move.display_name} "
            f"{format_date(self.env, move.invoice_date)} "
            f"{formatLang(self.env, move.amount_total, currency_obj=move.currency_id)}"
            for move in drafts[:10]
        ]
        return ", ".join(names) + (", ..." if drafts[10:] else "")

    def _check_earlier_returns(self):
        messages = []
        others = self._other_returns().filtered(lambda r: r.date_to < self.date_from)
        day_before = fields.Date.subtract(self.date_from, days=1)
        if others and others[-1].date_to != day_before:
            messages.append(
                self.env._(
                    "There is no return between %(last)s and %(this)s.",
                    last=others[-1].name,
                    this=self.name,
                )
            )
        changed, _books, differences = others._changed_after_closing(unseen=True)
        if changed:
            messages.append(
                self.env._(
                    "Entries changed after closing: %s. Correct that return until its "
                    "deadline. Later, book the difference here with grid 61 or 62.",
                    ", ".join(
                        f"{r.name} ({self._differences_text(differences[r.id])})"
                        for r in changed
                    ),
                )
            )
        return messages

    def _differences_text(self, differences):
        """54 -105,00 €; 03 -500,00 €"""
        return "; ".join(
            f"{code} {self._money(amount)}" for code, amount in differences.items()
        )

    def _changed_after_closing(self, unseen=False):
        """The closed returns of which the entries give other amounts now, those
        amounts {id: {grid: amount}}, and what is different {id: {grid: amount}}. One
        query for all of them. With unseen, less the changes that somebody closed a
        later return with."""
        closed = self.filtered(lambda r: r.state != "draft" and not r.replaced_by_ids)
        if not closed:
            return closed, {}, {}
        # An entry stays with the version of a return that had it first
        last = {before.id: r.id for r in closed for before in r._chain()}
        tags, found = closed._tags(), {}
        Line = self.env["account.move.line"].sudo()
        items = Line._search(
            Domain("parent_state", "=", "posted")
            & Domain(Line._get_tax_exigible_domain())
            & Domain("move_id.pan_be_vat_return_id", "in", list(last))
        )
        self.env.flush_all()
        rows = self.env.execute_query(
            SQL(
                """SELECT m.pan_be_vat_return_id, r.account_account_tag_id, SUM(l.balance)
                     FROM account_move_line l
                     JOIN account_move m ON m.id = l.move_id
                     JOIN account_account_tag_account_move_line_rel r
                       ON r.account_move_line_id = l.id
                    WHERE l.id IN %s AND r.account_account_tag_id IN %s
                 GROUP BY 1, 2""",
                items.subselect(),
                tuple(tags) or (0,),
            )
        )
        for return_id, tag_id, total in rows:
            grid = tags[tag_id]
            key = last[return_id], grid.code
            found[key] = found.get(key, 0.0) + grid.sign * float(total)
        books, differences = {}, {}
        for record in closed.sudo():
            now = books[record.id] = {
                code: grids.cents(found.get((record.id, code), 0.0))
                for code in grids.GRIDS
            }
            known = {line.grid: line.amount_books for line in record.line_ids}
            if unseen and record.changes_seen:
                known = record.changes_seen[-1][1]
            different = {
                code: grids.cents(now[code] - known.get(code, 0.0)) for code in now
            }
            if different := {
                code: amount for code, amount in different.items() if amount
            }:
                differences[record.id] = different
        return closed.filtered(lambda r: r.id in differences), books, differences

    def _check_earlier_entries(self):
        if not self._other_returns().filtered(
            lambda r: r.state != "draft" and r.date_to < self.date_from
        ):
            return self._check_before_first()
        if self.include_earlier:
            return []
        Line = self.env["account.move.line"].sudo()
        items = Line.search(
            self._base_domain()
            & self._earlier_domain()
            & Domain("move_id.pan_be_vat_return_id", "=", False)
            & Domain("tax_tag_ids", "in", list(self._tags()))
        )
        if not items:
            return []
        return [
            self.env._(
                "Entries from before this period that are on no return: %s. Tick "
                "Include Earlier Entries to add them.",
                self._names(items.move_id.sorted(lambda m: (m.date, m.id))),
            )
        ]

    def _check_before_first(self):
        """The books start with the first return here, or after the tax lock date"""
        domain = Domain("date", "<", self.date_from)
        if locked := self.company_id.sudo().tax_lock_date:
            domain &= Domain("date", ">", locked)
        for other in self._other_returns():
            domain &= ~other._days_domain()
        items = (
            self.env["account.move.line"]
            .sudo()
            .search(
                self._base_domain()
                & domain
                & Domain("move_id.pan_be_vat_return_id", "=", False)
                & Domain("tax_tag_ids", "in", list(self._tags()))
            )
        )
        if not items:
            return []
        first = min(items.mapped("date"))
        return [
            self.env._(
                "This is the first return here, and there are entries from %s on. Make "
                "the returns of before first, unless they were filed elsewhere.",
                format_date(self.env, first),
            )
        ]

    def _check_without_grid(self):
        """On a VAT account, without a tax and without a grid: closing leaves it there"""
        accounts = (
            self.env["account.tax.repartition.line"]
            .sudo()
            .search(
                [
                    ("company_id", "parent_of", self.company_id.id),
                    ("tax_id.country_id.code", "=", "BE"),
                    ("use_in_tax_closing", "=", True),
                ]
            )
            .account_id
        )
        returns = self.search([("company_id", "=", self.company_id.id)]).sudo()
        closing = returns.closing_move_id | returns.taken_back_ids
        items = (
            self.env["account.move.line"]
            .sudo()
            .search(
                self._base_domain()
                & self._days_domain()
                & Domain("account_id", "in", accounts.ids)
                & Domain("tax_line_id", "=", False)
                & Domain("tax_tag_ids", "=", False)
                & Domain("balance", "!=", 0)
                & Domain("move_id", "not in", closing.ids)
            )
        )
        if not items:
            return []
        return [
            self.env._(
                "On a VAT account without a tax grid, so not on the return: %s.",
                self._names(items.move_id),
            )
        ]

    def _check_customers_abroad(self):
        """44, 46 and 48 are on the intra-Community listing too, which is for customers
        with a VAT number of another EU country"""
        listing = self.env["partner.vat.intra"].sudo()
        period = self.company_id, self.date_from, self.date_to
        clients, messages = listing._get_intra_clients(*period), []
        wrong = [client for client in clients if client["issue"]]
        if wrong:
            names = [
                f"{client['partner_name']} ({client['issue']})" for client in wrong
            ]
            messages.append(
                self.env._(
                    "To correct for the intra-Community listing: %s.",
                    ", ".join(names[:10]) + (", ..." if names[10:] else ""),
                )
            )
        listed, on_return = sum(c["amount"] for c in clients), self._intra_total()
        intra = [t for t, g in grids.TAGS.items() if g.code in ("44", "46", "48")]
        earlier = self._items(intra).filtered(lambda ln: ln.date < self.date_from)
        if earlier:
            on_return -= grids.cents(-sum(earlier.sudo().mapped("balance")))
            messages.append(
                self.env._(
                    "On this return, but on the intra-Community listing of their own "
                    "period: %s. File that listing again.",
                    self._names(earlier.move_id),
                )
            )
        if not self.currency_id.is_zero(listed - on_return):
            messages.append(
                self.env._(
                    "The intra-Community listing has %(listed)s, grids 44 and 46 less 48 "
                    "have %(on_return)s.",
                    listed=self._money(listed),
                    on_return=self._money(on_return),
                )
            )
        return messages

    def _check_rules(self):
        return [
            self.env._(
                "%(rule)s: %(left)s and %(right)s.",
                rule=rule.text._translate(self.env.lang or "en_US"),
                left=self._money(left),
                right=self._money(right),
            )
            for rule, left, right in intervat_rules.broken(self._amounts())
        ] + [
            self.env._(
                "An amount in grid %(bases)s, but no VAT in grid %(taxes)s.",
                bases=self._codes(bases),
                taxes=self._codes(taxes),
            )
            for bases, taxes in intervat_rules.without_vat(self._amounts())
        ]

    def _codes(self, codes):
        return self.env._(" or ").join(codes)

    def _check_closing_date(self):
        """Odoo gives an entry in a locked period a later day by itself"""
        company = self.company_id.sudo()
        locks = company._get_violated_lock_dates(self.date_to, False, None)
        if not locks:
            return []
        return [
            self.env._(
                "The books are locked until %s, so the closing entry is dated after that.",
                format_date(self.env, locks[-1][0]),
            )
        ]

    def _check_branches(self):
        """The lock date holds for branches too, also for one that files itself"""
        own = self.company_id.sudo().search(
            [("id", "child_of", self.company_id.id), ("id", "!=", self.company_id.id)]
        )
        own = own.filtered(lambda c: c._pan_files_be_vat())
        closed = self.sudo().search(
            [
                ("company_id", "in", own.ids),
                ("state", "!=", "draft"),
                ("date_to", ">=", self.date_to),
            ]
        )
        still_open = own - closed.company_id
        if not still_open:
            return []
        return [
            self.env._(
                "This also locks the period of %s, with a return of its own that is not "
                "closed.",
                self._names(still_open),
            )
        ]

    def _check_file(self):
        messages, company = [], self.company_id
        labels = {
            "Street": self.env._("street"),
            "PostCode": self.env._("zip"),
            "City": self.env._("city"),
            "CountryCode": self.env._("country"),
            "EmailAddress": self.env._("email"),
            "Phone": self.env._("phone"),
        }
        missing = [
            labels[name]
            for name, value in self._declarant_values()
            if not value and name in labels
        ]
        if missing:
            messages.append(
                self.env._(
                    "Missing on %(company)s for the Intervat file: %(fields)s.",
                    company=company.display_name,
                    fields=", ".join(missing),
                )
            )
        if self.replaces_id and not self.replaces_id.intervat_reference:
            messages.append(
                self.env._(
                    "Return %s has no Intervat reference, so the file does not say "
                    "which return it corrects.",
                    self.replaces_id.name,
                )
            )
        return messages
