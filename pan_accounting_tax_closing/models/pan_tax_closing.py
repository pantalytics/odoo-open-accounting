# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""The entry that closes a VAT period.

For the return of a country, this is all there is to call::

    closing = env["pan.tax.closing"]._pan_close(
        companies,         # what is on the return. The first one files and pays it
        date_from,
        date_to,
        amount=None,       # as filed: positive to pay, negative to reclaim. None: as booked
        date_due=None,     # None: the end of the month after the period
    )
    closing.move_ids       # one entry for each company, none if there is nothing to move
    closing.amount_due     # what is not paid yet
    closing.action_draft() # takes the entries back

The same call again books what changed. A return that knows its own journal items makes the
record itself, with a link to the return, and overrides ``_pan_by_return`` and
``_pan_domain``. The country of such a return is in ``_pan_country_returns`` of the company:
there nobody makes a closing by hand."""

from collections import defaultdict
from datetime import timedelta

from dateutil.relativedelta import relativedelta

from odoo import Command, api, fields, models
from odoo.exceptions import RedirectWarning, UserError, ValidationError
from odoo.fields import Domain
from odoo.tools import SQL, format_amount, format_date

# In the context while a return makes its closing. An object: no client can send it.
BY_COUNTRY = object()

FIXED = {
    "company_id",
    "company_ids",
    "country_id",
    "date_from",
    "date_to",
}


class PanTaxClosing(models.Model):
    _name = "pan.tax.closing"
    _description = "Tax Closing"
    _inherit = ["pan.flow.fields", "mail.thread"]
    _order = "date_to desc, id desc"
    _check_company_auto = True

    state = fields.Selection(
        [("draft", "Draft"), ("posted", "Posted")],
        default="draft",
        required=True,
        readonly=True,
        copy=False,
        tracking=True,
    )
    company_id = fields.Many2one(
        "res.company",
        required=True,
        default=lambda self: self._default_company(),
        index=True,
    )
    company_ids = fields.Many2many(
        "res.company",
        string="Companies",
        compute="_compute_company_ids",
        store=True,
        readonly=False,
        precompute=True,
    )
    country_id = fields.Many2one(
        "res.country",
        compute="_compute_country_id",
        store=True,
        readonly=False,
        precompute=True,
        required=True,
    )
    currency_id = fields.Many2one(related="company_id.currency_id")
    date_from = fields.Date(string="From", required=True)
    date_to = fields.Date(string="To", required=True)
    date_due = fields.Date(
        string="Due Date",
        compute="_compute_date_due",
        store=True,
        readonly=False,
        precompute=True,
        required=True,
    )
    journal_id = fields.Many2one(
        "account.journal",
        compute="_compute_journal_id",
        store=True,
        readonly=False,
        precompute=True,
        required=True,
        domain="[('type', '=', 'general')]",
        check_company=True,
    )
    partner_id = fields.Many2one(
        "res.partner",
        string="Tax Office",
        compute="_compute_partner_id",
        store=True,
        readonly=False,
        precompute=True,
        check_company=True,
    )
    amount_booked = fields.Monetary(
        string="VAT in the Books",
        compute="_compute_amount_booked",
        help="Positive is to pay, negative is to reclaim.",
    )
    is_rounded = fields.Boolean(string="Filed in Whole Units")
    amount_filed = fields.Monetary(
        string="Filed Amount",
        compute="_compute_amount_filed",
        store=True,
        readonly=False,
        precompute=True,
        help="Positive is to pay, negative is to reclaim.",
    )
    line_ids = fields.One2many(
        "pan.tax.closing.line", "closing_id", string="Accounts", readonly=True
    )
    move_ids = fields.One2many(
        "account.move", "pan_tax_closing_id", string="Entries", readonly=True
    )
    move_count = fields.Integer(compute="_compute_amounts")
    amount_total = fields.Monetary(
        string="To Pay",
        compute="_compute_amounts",
        help="Negative is to reclaim.",
    )
    amount_due = fields.Monetary(string="Amount Due", compute="_compute_amounts")
    by_return = fields.Boolean(compute="_compute_by_return")
    can_post = fields.Boolean(compute="_compute_by_return")

    _dates = models.Constraint(
        "CHECK(date_to >= date_from)", "The last day is before the first day."
    )

    # --- Defaults --------------------------------------------------------------------

    @api.model
    def _default_company(self):
        """The first selected one that closes here"""
        companies = self.env.company | self.env.companies
        return (
            companies.filtered(lambda company: company._pan_closing_countries())[:1]
            or self.env.company
        )

    @api.model
    def default_get(self, fields_list):
        """The period after the last one, else the last quarter that is over"""
        values = super().default_get(fields_list)
        if not {"date_from", "date_to"} <= set(fields_list) or {
            "default_date_from",
            "default_date_to",
        } & set(self.env.context):
            return values
        company = values.get("company_id") or self._default_company().id
        last = self.search([("company_id", "=", company)], limit=1)
        if last:
            start = last.date_to + timedelta(days=1)
            before = relativedelta(start, last.date_from)
            months = max(before.years * 12 + before.months, 1)
        else:
            today = fields.Date.context_today(self)
            months = 3
            start = fields.Date.start_of(today, "quarter") - relativedelta(months=3)
        end = start + relativedelta(months=months, days=-1)
        values["date_from"] = start
        # Not one that is still running: it cannot be closed yet
        values["date_to"] = end < fields.Date.context_today(self) and end
        return values

    @api.depends("company_id", "date_from", "date_to")
    def _compute_display_name(self):
        for closing in self:
            closing.display_name = self.env._(
                "%(company)s: %(first)s - %(last)s",
                company=closing.company_id.name,
                first=format_date(self.env, closing.date_from),
                last=format_date(self.env, closing.date_to),
            )

    @api.depends("company_id")
    def _compute_company_ids(self):
        for closing in self:
            closing.company_ids = closing.company_id and (
                closing.company_id._pan_tax_companies()
            )

    @api.depends("company_id")
    def _compute_country_id(self):
        for closing in self:
            company = closing.company_id
            country = company.account_fiscal_country_id
            if company and closing._pan_refusal(company, country):
                country = company._pan_closing_countries()[:1] or country
            closing.country_id = country

    @api.depends("date_to")
    def _compute_date_due(self):
        for closing in self:
            closing.date_due = closing.date_to and closing.date_to + relativedelta(
                months=1, day=31
            )

    @api.depends("company_id")
    def _compute_journal_id(self):
        for closing in self:
            closing.journal_id = closing._pan_journal(closing.company_id)

    @api.depends("company_id")
    def _compute_partner_id(self):
        for closing in self:
            closing.partner_id = (
                closing.company_id
                and closing.company_id._pan_tax_setting("pan_tax_office_id")
            )

    def _pan_journal(self, company):
        Journal = self.env["account.journal"]
        if not company:
            return Journal
        own = company.sudo().root_id
        others = own.currency_exchange_journal_id | own.tax_cash_basis_journal_id
        return company._pan_tax_setting("pan_tax_closing_journal_id") or Journal.search(
            [
                *Journal._check_company_domain(company),
                ("type", "=", "general"),
                ("id", "not in", others.ids),
            ],
            limit=1,
        )

    @api.depends("state", "company_ids", "country_id", "date_from", "date_to")
    def _compute_amount_booked(self):
        for closing in self:
            if closing.state == "posted":
                rows = closing.line_ids.filtered(lambda line: line.kind == "vat")
                total = -sum(rows.mapped("balance"))
            elif closing.company_id and closing.date_from and closing.date_to:
                total = -sum(closing._pan_vat().values())
            else:
                total = 0
            closing.amount_booked = total

    @api.depends("is_rounded", "company_ids", "country_id", "date_from", "date_to")
    def _compute_amount_filed(self):
        for closing in self:
            if closing.state == "draft":
                amount = closing.is_rounded and closing.amount_booked
                sign = -1 if amount and amount < 0 else 1
                closing.amount_filed = sign * int(abs(amount or 0) + 0.5)

    @api.depends(
        "move_ids.state",
        "move_ids.line_ids.amount_residual",
        "move_ids.reversal_move_ids.state",
    )
    def _compute_amounts(self):
        for closing in self:
            moves = closing._pan_booked_moves()
            due = moves.line_ids.filtered("date_maturity")
            closing.amount_total = -sum(due.mapped("balance"))
            closing.amount_due = -sum(due.mapped("amount_residual"))
            closing.move_count = len(moves)

    @api.depends("company_id", "country_id")
    def _compute_by_return(self):
        for closing in self:
            closing.by_return = closing._pan_by_return()
            closing.can_post = not closing.by_return and not closing._pan_refusal(
                closing.company_id, closing.country_id
            )

    # --- Not next to the return of a country -----------------------------------------

    @api.model
    def _pan_refusal(self, company, country):
        """Why this company does not close here for this country, or False"""
        if (
            self.env.context.get("pan_tax_closing") is BY_COUNTRY
            or not company
            or country != company.sudo().root_id.account_fiscal_country_id
            or not company._pan_country_return()
        ):
            return False
        return self.env._(
            "%(company)s closes its VAT periods with its own return: %(name)s.",
            company=company.sudo().name,
            name=company._pan_country_return_name(),
        )

    @api.constrains("company_id", "country_id")
    def _check_country_return(self):
        for closing in self:
            if closing._pan_by_return():
                continue
            if refusal := closing._pan_refusal(closing.company_id, closing.country_id):
                raise ValidationError(refusal)

    @api.model
    def _pan_by_hand(self):
        """The closings that no return made"""
        return Domain.TRUE

    @api.model
    def _get_view_cache_key(self, view_id=None, view_type="form", **options):
        key = super()._get_view_cache_key(view_id, view_type, **options)
        return (*key, self._pan_can_create())

    @api.model
    def _get_view(self, view_id=None, view_type="form", **options):
        arch, view = super()._get_view(view_id, view_type, **options)
        if not self._pan_can_create():
            arch.set("create", "0")
        return arch, view

    @api.model
    def _pan_can_create(self):
        return any(company._pan_closing_countries() for company in self.env.companies)

    # --- For the return of a country -------------------------------------------------

    @api.model
    def _pan_close(self, companies, date_from, date_to, amount=None, date_due=None):
        """See the top of this file"""
        self = self.with_context(pan_tax_closing=BY_COUNTRY)  # noqa: PLW0642
        closing = self.search(
            [
                ("company_id", "=", companies[0].id),
                ("country_id", "=", companies[0].account_fiscal_country_id.id),
                ("date_from", "=", date_from),
                ("date_to", "=", date_to),
            ],
            limit=1,
        ).filtered(lambda closing: not closing._pan_by_return())
        if closing:
            if closing._pan_companies() != companies:
                if closing.state != "draft":
                    raise UserError(
                        self.env._(
                            "%s is posted for other companies.", closing.display_name
                        )
                    )
                closing.company_ids = companies
        else:
            closing = self.create(
                {
                    "company_id": companies[0].id,
                    "company_ids": [Command.set(companies.ids)],
                    "date_from": date_from,
                    "date_to": date_to,
                }
            )
        values = {"is_rounded": amount is not None, "amount_filed": amount or 0}
        if date_due:
            values["date_due"] = date_due
        closing.write(values)
        closing.action_post()
        context = dict(self.env.context)
        del context["pan_tax_closing"]
        return closing.with_context(context)

    def _pan_by_return(self):
        """Whether a return of a country decides what this closing moves"""
        self.ensure_one()
        return False

    def _pan_domain(self):
        """The posted VAT items this closing is about. What was entered late, in a period
        that is closed already, comes along with the next one: the closings before it are
        taken off."""
        self.ensure_one()
        first = min([self.date_from, *self._pan_others().mapped("date_from")])
        Item = self.env["account.move.line"]
        # A correction by hand, with a tax grid and without a tax
        accounts = (
            self.env["account.tax.repartition.line"]
            .search(
                [
                    ("company_id", "in", self._pan_companies().sudo().parent_ids.ids),
                    ("tax_id.country_id", "=", self.country_id.id),
                    ("use_in_tax_closing", "=", True),
                ]
            )
            .account_id
        )
        domain = (
            Domain("date", ">=", first)
            & Domain("date", "<=", self.date_to)
            & Domain("account_id.internal_group", "in", ("asset", "liability"))
            # VAT of an invoice that is not paid stays where it waits (cash basis)
            & Domain(Item._get_tax_exigible_domain())
            & (
                Domain("tax_repartition_line_id.use_in_tax_closing", "=", True)
                & Domain("tax_line_id.country_id", "=", self.country_id.id)
                | Domain("tax_line_id", "=", False)
                & Domain("tax_tag_ids.country_id", "=", self.country_id.id)
                & Domain("account_id", "in", accounts.ids)
            )
        )
        # Has its own return and its own payment
        if oss := self.env.ref("l10n_eu_oss.tag_oss", raise_if_not_found=False):
            domain &= Domain("tax_tag_ids", "not in", oss.ids)
        return domain

    def _pan_limit(self):
        """How much of a difference between the books and the return is still rounding"""
        return 10

    # --- What to move ----------------------------------------------------------------

    def _pan_companies(self):
        """All of them. The field leaves out, without a word, what the user did not select
        or may not see."""
        self.ensure_one()
        companies = self.company_id | self.company_ids
        if self.id:
            self.flush_recordset(["company_ids"])
            rel = self._fields["company_ids"]
            rows = self.env.execute_query(
                SQL(
                    "SELECT %s FROM %s WHERE %s = %s",
                    SQL.identifier(rel.column2),
                    SQL.identifier(rel.relation),
                    SQL.identifier(rel.column1),
                    self.id,
                )
            )
            companies |= companies.browse(row[0] for row in rows)
        return companies._origin

    def _pan_all_companies(self):
        """Search what belongs to all companies of the return, also when they are not
        selected. Leaving one out would make a wrong amount without a word."""
        self.ensure_one()
        companies = self._pan_companies()
        missing = companies - self.env.user.company_ids
        if missing and not self.env.su:
            raise UserError(
                self.env._(
                    "This return is also of %s. Ask somebody who has access to all "
                    "companies on it.",
                    ", ".join(missing.sudo().mapped("name")),
                )
            )
        others = self.env["res.company"].browse(
            self.env.context.get("allowed_company_ids", [])
        )
        return self.with_context(
            allowed_company_ids=(companies | others).ids
        ).with_company(self.company_id)

    def _pan_others(self):
        return self.search(
            [
                ("company_id", "=", self.company_id.id),
                ("country_id", "=", self.country_id.id),
                ("state", "=", "posted"),
                ("id", "not in", self._origin.ids),
            ]
        )

    def _pan_heads(self):
        """{company: the one that has its entry}. A branch has the accounts of the company
        above it, so together they have one entry."""
        main, companies = self.company_id._origin, self._pan_companies()
        heads = {}
        for company in companies:
            above = [c for c in company.sudo().parent_ids.sudo(False) if c in companies]
            heads[company] = above[0]
        # The company that files has the entry, also when it is a branch itself
        first = heads[main]
        return {
            company: main if head == first else head for company, head in heads.items()
        }

    def _pan_vat(self):
        """{(company of the entry, account, tax group): balance} that is to be moved"""
        self = self._pan_all_companies()  # noqa: PLW0642
        heads, found = self._pan_heads(), defaultdict(float)
        for company, account, group, balance in self.env[
            "account.move.line"
        ]._read_group(
            self._pan_domain()
            & Domain("company_id", "in", [company.id for company in heads])
            & Domain("parent_state", "=", "posted"),
            ["company_id", "account_id", "tax_group_id"],
            ["balance:sum"],
        ):
            found[heads[company], account, group] += balance
        if not self._pan_by_return():
            own = set(heads.values())
            for line in self._pan_others().line_ids:
                if line.kind == "vat" and line.company_id in own:
                    key = (line.company_id, line.account_id, line.tax_group_id)
                    found[key] -= line.balance
        currency = self.currency_id
        return {
            key: currency.round(balance)
            for key, balance in found.items()
            if not currency.is_zero(balance)
        }

    def _pan_group(self, vat):
        """The tax group with the accounts to pay and to reclaim on, for what has no group
        of its own with accounts"""
        Group = self.env["account.tax.group"]

        def complete(group):
            return group.tax_payable_account_id and group.tax_receivable_account_id

        used = defaultdict(float)
        for (company, _account, group), balance in vat.items():
            if company == self.company_id and complete(group):
                used[group] += abs(balance)
        if used:
            return max(used, key=lambda group: (used[group], -group.id))
        groups = Group.search(
            [
                *Group._check_company_domain(self.company_id),
                ("country_id", "=", self.country_id.id),
            ]
        )
        if oss := self.env.ref("l10n_eu_oss.tag_oss", raise_if_not_found=False):
            groups -= (
                self.env["account.tax.repartition.line"]
                .search([("tag_ids", "in", oss.ids)])
                .tax_id.tax_group_id
            )
        found = groups.filtered(complete)[:1]
        if not found:
            message = self.env._(
                "Fill in the Tax Payable Account and the Tax Receivable Account on a tax "
                "group of %s.",
                self.country_id.name,
            )
            # Only an administrator can do it, and only when there is one to open
            manager = self.env.user.has_group("account.group_account_manager")
            if not groups or not manager:
                raise UserError(message)
            raise RedirectWarning(
                message,
                groups._get_records_action(name=self.env._("Tax Groups")),
                self.env._("Tax Groups"),
            )
        return found

    def _pan_advance(self, groups):
        """{account: balance} of what was paid in advance for this return"""
        accounts = groups.advance_tax_payment_account_id
        if not accounts:
            return {}
        own = self._pan_booked_moves()
        rows = self.env["account.move.line"]._read_group(
            [
                ("account_id", "in", accounts.ids),
                (
                    "company_id",
                    "in",
                    [
                        c.id
                        for c, h in self._pan_heads().items()
                        if h == self.company_id
                    ],
                ),
                ("parent_state", "=", "posted"),
                ("date", "<=", self.date_to),
                ("move_id", "not in", own.ids),
            ],
            ["account_id"],
            ["balance:sum"],
        )
        return {account: balance for account, balance in rows if balance}

    def _pan_member_account(self, company, other, balance):
        """Where one member owes the other: ``balance`` is what is booked on it"""
        account = company._pan_tax_setting("pan_tax_group_account_id")
        if not account:
            partner = other.sudo().partner_id.sudo(False).with_company(company)
            account = (
                partner.property_account_receivable_id
                if balance > 0
                else partner.property_account_payable_id
            )
        return account

    def _pan_target(self):
        """What has to be on the entries: [(company, account, partner, kind, group,
        balance)], zero per company"""
        main, currency = self.company_id, self.currency_id
        vat = self._pan_vat()
        default = self._pan_group(vat)
        rows, net, members = [], defaultdict(float), defaultdict(float)
        for (company, account, group), balance in vat.items():
            rows.append((company, account, None, "vat", group, -balance))
            if company != main:
                members[company] += balance
                continue
            if not (group.tax_payable_account_id and group.tax_receivable_account_id):
                group = default
            pair = (group.tax_payable_account_id, group.tax_receivable_account_id)
            net[pair] += balance
        pay = (default.tax_payable_account_id, default.tax_receivable_account_id)
        for company, balance in members.items():
            balance = currency.round(balance)
            if currency.is_zero(balance):
                continue
            for here, there, amount in (
                (company, main, balance),
                (main, company, -balance),
            ):
                account = self._pan_member_account(here, there, amount)
                partner = there.sudo().partner_id
                rows.append((here, account, partner, "member", None, amount))
            net[pay] += balance
        if self.is_rounded:
            booked = currency.round(-sum(net.values()))
            difference = currency.round(self.amount_filed - booked)
            if abs(difference) > self._pan_limit():
                raise UserError(
                    self.env._(
                        "The books say %(booked)s and the return %(filed)s. That is more "
                        "than rounding.",
                        booked=format_amount(self.env, booked, currency),
                        filed=format_amount(self.env, self.amount_filed, currency),
                    )
                )
            if difference:
                account = main._pan_tax_rounding_account(difference)
                if not account:
                    raise UserError(
                        self.env._(
                            "Choose the Tax Rounding Account under Settings > Accounting."
                        )
                    )
                rows.append((main, account, None, "rounding", None, difference))
                net[pay] -= difference
        groups = default | self.env["account.tax.group"].union(
            *[group for (company, _a, group) in vat if company == main]
        )
        for account, balance in self._pan_advance(groups).items():
            rows.append((main, account, None, "advance", None, -balance))
            net[pay] += balance
        for (payable, receivable), balance in net.items():
            balance = currency.round(balance)
            if not currency.is_zero(balance):
                account = payable if balance < 0 else receivable
                rows.append((main, account, self.partner_id, "due", None, balance))
        return rows

    # --- Entries ---------------------------------------------------------------------

    def _pan_booked_moves(self):
        moves = self.sudo().move_ids.filtered(lambda move: move.state == "posted")
        return moves | moves._pan_reversals()

    def _pan_serialize(self):
        """Two people at once: the second one starts again, and sees what the first did"""
        self.env.cr.execute(
            SQL(
                "UPDATE res_company SET write_date = write_date WHERE id = %s",
                self.company_id.id,
            )
        )

    def _pan_check_over(self):
        """The lock date would be in the future: what is invoiced until then would go to
        the period after it. Also for a company that stops on the way: its last period
        ends on its last day, and is closed the day after."""
        if self.date_to >= fields.Date.context_today(self):
            raise UserError(
                self.env._(
                    "This period can be closed after %s.",
                    format_date(self.env, self.date_to),
                )
            )

    def _pan_check_period(self):
        """Every day in one closing, in order"""
        if self._pan_by_return():
            return
        others = self._pan_others()
        after = others.filtered(lambda other: other.date_to >= self.date_from)
        if after:
            raise UserError(
                self.env._("There is a closing already: %s.", after[-1].display_name)
            )
        if others and others[0].date_to + timedelta(days=1) != self.date_from:
            raise UserError(
                self.env._(
                    "Close the period from %s first.",
                    format_date(self.env, others[0].date_to + timedelta(days=1)),
                )
            )

    def action_post(self):
        for closing in self:
            closing.check_access("write")
            closing._check_country_return()
            closing = closing._pan_all_companies()
            closing._pan_serialize()
            closing._pan_check_over()
            closing._pan_check_companies()
            if closing.state == "draft":
                closing._pan_check_period()
            elif not closing._pan_by_return():
                closing._pan_check_last()
            closing._pan_book()
            closing._pan_lock()
            closing.sudo().state = "posted"
        return True

    def _pan_check_companies(self):
        wrong = self._pan_companies().filtered(
            lambda company: company.currency_id != self.currency_id
        )
        if wrong:
            raise UserError(
                self.env._("%s has another currency.", ", ".join(wrong.mapped("name")))
            )

    def _pan_check_last(self):
        later = self._pan_others().filtered(lambda other: other.date_to > self.date_to)
        if later:
            raise UserError(
                self.env._("Reset %s to draft first.", later[0].display_name)
            )

    def _pan_book(self):
        """Books what has to be there less what is there already"""
        drafts = self.sudo().move_ids.filtered(lambda move: move.state == "draft")
        drafts._pan_take_back()
        rows, currency = self._pan_target(), self.currency_id
        todo = defaultdict(float)
        due = set()
        for company, account, partner, kind, _group, balance in rows:
            key = (company, account.id, partner.id if partner else False)
            todo[key] += balance
            if kind == "due":
                due.add(key)
                if not account.reconcile:
                    # Else a payment cannot be matched with it
                    account.sudo().reconcile = True
        for item in self._pan_booked_moves().line_ids:
            key = (item.company_id, item.account_id.id, item.partner_id.id)
            todo[key] -= item.balance
            if item.date_maturity:
                due.add(key)
        entries = defaultdict(list)
        for key, balance in todo.items():
            if not currency.is_zero(balance):
                entries[key[0]].append((key, currency.round(balance)))
        moves = self.env["account.move"]
        for company, items in entries.items():
            journal = self.journal_id
            if company != self.company_id:
                journal = self._pan_journal(company)
            lock = company._get_user_fiscal_lock_date(journal)
            date = max(self.date_to, lock + timedelta(days=1))
            move = moves.with_company(company).create(
                {
                    "move_type": "entry",
                    "company_id": company.id,
                    "journal_id": journal.id,
                    "date": date,
                    "ref": self._pan_ref(),
                    "line_ids": [
                        Command.create(
                            {
                                "account_id": account,
                                "partner_id": partner,
                                "name": self._pan_ref(),
                                "balance": balance,
                                "currency_id": currency.id,
                                "date_maturity": self.date_due
                                if (company, account, partner) in due
                                else False,
                                "tax_ids": [Command.clear()],
                            }
                        )
                        for (_company, account, partner), balance in items
                    ],
                }
            )
            move.sudo().pan_tax_closing_id = self
            moves |= move
        moves._post(soft=False)
        self.line_ids.sudo().unlink()
        self.env["pan.tax.closing.line"].sudo().create(
            [
                {
                    "closing_id": self.id,
                    "company_id": company.id,
                    "account_id": account.id,
                    "partner_id": partner and partner.id,
                    "tax_group_id": group and group.id,
                    "kind": kind,
                    # As it was on the VAT account; the rest as it is booked
                    "balance": -balance if kind == "vat" else balance,
                }
                for company, account, partner, kind, group, balance in rows
            ]
        )

    def _pan_ref(self):
        return self.env._(
            "VAT %(first)s - %(last)s",
            first=format_date(self.env, self.date_from),
            last=format_date(self.env, self.date_to),
        )

    def _pan_lock(self):
        """Not back: a day that was locked stays locked. The closing for a foreign VAT
        number leaves the date to the return of the company itself: it has only one."""
        main = self.company_id
        if (
            not self._pan_by_return()
            and self.country_id != main.sudo().root_id.account_fiscal_country_id
            and main._pan_country_return()
        ):
            return
        for company in set(self._pan_heads().values()):
            last = self._pan_last_day(company)
            if not company.tax_lock_date or company.tax_lock_date < last:
                company.sudo().tax_lock_date = last

    def _pan_last_day(self, company):
        """Until when the return speaks for this company: one that left a VAT group files
        the rest of the period itself"""
        return self.date_to

    def action_draft(self):
        """Takes the entries back. The lock date stays: to change an entry of the period,
        make an exception to it."""
        for closing in self.filtered(lambda closing: closing.state == "posted"):
            closing.check_access("write")
            closing = closing._pan_all_companies()
            closing._pan_serialize()
            if not closing._pan_by_return():
                closing._pan_check_last()
            moves = closing._pan_booked_moves()
            items = moves.line_ids
            matched = (
                items.matched_debit_ids.debit_move_id
                | items.matched_credit_ids.credit_move_id
            ) - items
            if matched:
                raise UserError(
                    self.env._(
                        "%s is matched with this closing. Undo that first.",
                        ", ".join(matched.move_id.mapped("name")),
                    )
                )
            closing.move_ids.with_context(pan_tax_closing_reset=True)._pan_take_back(
                closing._pan_companies() | closing.line_ids.company_id
            )
            closing.line_ids.sudo().unlink()
            closing.sudo().state = "draft"
        return True

    def _pan_flow_fields(self):
        return super()._pan_flow_fields() | {"line_ids", "move_ids"}

    def write(self, vals):
        if FIXED & set(vals) and any(closing.state != "draft" for closing in self):
            raise UserError(self.env._("Reset the closing to draft to change it."))
        return super().write(vals)

    @api.ondelete(at_uninstall=False)
    def _unlink_except_posted(self):
        if any(closing.state != "draft" for closing in self):
            raise UserError(self.env._("Reset the closing to draft to delete it."))

    def action_view_moves(self):
        self.ensure_one()
        moves = self._pan_booked_moves()
        action = {
            "type": "ir.actions.act_window",
            "name": self.env._("Closing Entries"),
            "res_model": "account.move",
            "view_mode": "list,form",
            "domain": [("id", "in", moves.ids)],
            "context": {"create": False},
        }
        if len(moves) == 1:
            action |= {"view_mode": "form", "res_id": moves.id}
        return action


class PanTaxClosingLine(models.Model):
    """What a closing moved. The next one takes it off, so it books what came later."""

    _name = "pan.tax.closing.line"
    _description = "Tax Closing Line"
    _order = "company_id, id"

    closing_id = fields.Many2one(
        "pan.tax.closing", required=True, ondelete="cascade", index=True
    )
    company_id = fields.Many2one("res.company", required=True)
    currency_id = fields.Many2one(related="closing_id.currency_id")
    account_id = fields.Many2one("account.account", required=True)
    partner_id = fields.Many2one("res.partner")
    tax_group_id = fields.Many2one("account.tax.group", ondelete="set null")
    kind = fields.Selection(
        [
            ("vat", "VAT"),
            ("member", "Member of the VAT Group"),
            ("rounding", "Rounding"),
            ("advance", "Paid in Advance"),
            ("due", "To Pay or Reclaim"),
        ],
        required=True,
    )
    balance = fields.Monetary()
