# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from collections import defaultdict

from odoo import Command, api, fields, models
from odoo.exceptions import AccessError, UserError
from odoo.tools import SQL, format_date

ALWAYS = (
    "asset_receivable",
    "liability_payable",
    "asset_cash",
    "liability_credit_card",
)
GROUPS = ("asset", "liability", "equity")
# What cost an amount at the time, and is not to be paid or received
NEVER = ("asset_fixed", "asset_prepayments", "equity", "equity_unaffected")


class PanRevaluation(models.TransientModel):
    _name = "pan.revaluation"
    _description = "Unrealized Currency Gains and Losses"
    _check_company_auto = True

    company_id = fields.Many2one(
        "res.company", required=True, default=lambda self: self.env.company
    )
    company_currency_id = fields.Many2one(related="company_id.currency_id")
    date = fields.Date(
        required=True,
        default=lambda self: fields.Date.subtract(
            fields.Date.start_of(fields.Date.context_today(self), "month"), days=1
        ),
    )
    journal_id = fields.Many2one(
        "account.journal",
        domain="[('type', '=', 'general')]",
        compute="_compute_settings",
        store=True,
        readonly=False,
        check_company=True,
    )
    income_account_id = fields.Many2one(
        "account.account",
        string="Gains Account",
        domain="[('internal_group', 'in', ('income', 'expense'))]",
        compute="_compute_settings",
        store=True,
        readonly=False,
        check_company=True,
    )
    expense_account_id = fields.Many2one(
        "account.account",
        string="Losses Account",
        domain="[('internal_group', 'in', ('income', 'expense'))]",
        compute="_compute_settings",
        store=True,
        readonly=False,
        check_company=True,
    )
    rate_ids = fields.One2many(
        "pan.revaluation.rate",
        "revaluation_id",
        string="Rates",
        compute="_compute_rate_ids",
        store=True,
        readonly=False,
    )
    line_ids = fields.One2many(
        "pan.revaluation.line",
        "revaluation_id",
        string="Accounts",
        compute="_compute_line_ids",
        store=True,
    )
    difference = fields.Monetary(
        string="Unrealized Result",
        currency_field="company_currency_id",
        compute="_compute_difference",
    )

    @api.depends("company_id", "date")
    def _compute_display_name(self):
        for report in self:
            day = format_date(self.env, report.date) if report.date else ""
            report.display_name = self.env._("Unrealized Currency Results %s", day)

    @api.depends("company_id")
    def _compute_settings(self):
        for report in self:
            setting = report.company_id._pan_revaluation_setting
            report.journal_id = setting("journal")
            report.income_account_id = setting("income_account")
            report.expense_account_id = setting("expense_account")

    @api.depends("company_id", "date")
    def _compute_rate_ids(self):
        for report in self:
            report.rate_ids = [Command.clear()] + [
                Command.create(vals) for vals in report._pan_rates().values()
            ]

    @api.depends("company_id", "date", "rate_ids.rate")
    def _compute_line_ids(self):
        for report in self:
            report.line_ids = [Command.clear()] + [
                Command.create(vals) for vals in report._pan_rows()
            ]

    @api.depends("line_ids.difference")
    def _compute_difference(self):
        for report in self:
            report.difference = sum(report.line_ids.mapped("difference"))

    # --- Amounts ---------------------------------------------------------------------

    def _pan_companies(self):
        """The company and its branches. One that is not selected on the screen, and has
        something in a foreign currency, is not passed over in silence."""
        self.ensure_one()
        company = self.company_id._origin or self.company_id
        family = self.env["res.company"].sudo().search([("id", "child_of", company.id)])
        missing = family - self.env.companies
        if company in missing or (missing and self._pan_open(missing, False)):
            raise UserError(
                self.env._(
                    "Select %s in the company menu too.",
                    ", ".join(missing.mapped("display_name")),
                )
            )
        return (family & self.env.companies).sudo(False)

    def _pan_done(self, companies):
        """What is booked for this day already"""
        return (
            self.env["account.move"]
            .sudo()
            .search(
                [
                    ("pan_revaluation", "=", True),
                    ("date", "=", self.date),
                    ("company_id", "in", companies.ids),
                    ("state", "in", ("draft", "posted")),
                ]
            )
            ._pan_revaluation_entries()
        )

    def _pan_open(self, companies, done):
        """[(company id, account id, currency id, in currency, booked)]"""
        done = done or self._pan_done(companies)
        return (
            self.env["account.move.line"]
            .sudo()
            ._pan_open_on(
                self.date,
                SQL(
                    """l.company_id IN %s AND l.currency_id != c.currency_id
                       AND l.move_id NOT IN %s
                       AND split_part(a.account_type, '_', 1) IN %s
                       AND (a.pan_revaluation IS NOT NULL OR a.account_type IN %s
                            OR a.currency_id != c.currency_id
                               AND a.account_type NOT IN %s)""",
                    companies._ids,
                    done._ids or (0,),
                    GROUPS,
                    ALWAYS,
                    NEVER,
                ),
                key=SQL("l.company_id, l.account_id, l.currency_id"),
            )
        )

    def _pan_rates(self):
        """{currency id: values} of the currencies that are open. The rate and its day
        are those of the root company; without one the rate is 0."""
        if not self.company_id or not self.date:
            return {}
        companies = self._pan_companies()
        currencies = (
            self.env["res.currency"]
            .with_context(active_test=False)
            .browse(
                {row[2] for row in self._pan_open(companies, False) if any(row[3:])}
            )
            .sorted("name")
        )
        own = self.company_id.currency_id
        days = dict(
            self.env["res.currency.rate"]
            .sudo()
            ._read_group(
                [
                    ("currency_id", "in", (currencies | own).ids),
                    ("company_id", "in", (False, self.company_id.root_id.id)),
                    ("name", "<=", self.date),
                ],
                ["currency_id"],
                ["name:max"],
            )
        )
        result = {}
        for currency in currencies:
            # A currency that is the base of the others has no rates of its own
            day = days.get(currency) or days.get(own)
            rate = day and self.env["res.currency"]._get_conversion_rate(
                own, currency, self.company_id, self.date
            )
            result[currency.id] = {
                "currency_id": currency.id,
                "rate": rate or 0,
                "date": day,
            }
        return result

    def _pan_rows(self):
        if not self.company_id or not self.date:
            return []
        companies = self._pan_companies()
        rates = {rate.currency_id.id: rate.rate for rate in self.rate_ids}
        own = self.company_id.currency_id
        Account = self.env["account.account"].with_company(self.company_id).sudo()
        rows, late = [], None
        for company, account, currency, foreign, booked in self._pan_open(
            companies, False
        ):
            foreign = self.env["res.currency"].browse(currency).round(foreign)
            booked = own.round(booked)
            if not foreign and not booked:
                continue
            if currency not in rates:
                # Booked after the rates were looked up
                late = late or self._pan_rates()
                rates[currency] = late[currency]["rate"]
            rate = rates[currency]
            excluded = Account.browse(account).pan_revaluation == "no"
            value = own.round(foreign / rate) if rate or not foreign else booked
            rows.append(
                {
                    "company_id": company,
                    "account_id": account,
                    "currency_id": currency,
                    "amount_currency": foreign,
                    "rate": rate,
                    "booked": booked,
                    "value": value,
                    "difference": 0 if excluded else own.round(value - booked),
                    "excluded": excluded,
                }
            )
        order = {company.id: number for number, company in enumerate(companies)}
        rows.sort(
            key=lambda row: (
                self.env["res.currency"].browse(row["currency_id"]).name,
                order[row["company_id"]],
                Account.browse(row["account_id"]).code or "",
            )
        )
        return [{**row, "sequence": number} for number, row in enumerate(rows)]

    # --- Entries ---------------------------------------------------------------------

    def action_book(self):
        """For each company one entry on the day itself, that is taken back the next day.
        Again for the same day: only what changed."""
        self.ensure_one()
        if not self.env.user.has_group("account.group_account_user"):
            raise AccessError(self.env._("Only a bookkeeper can do this."))
        self.env["account.move"].check_access("create")
        companies = self._pan_companies()
        # Two people at once: the second one waits, and starts again with what the first
        # one booked.
        self.env.cr.execute(
            SQL(
                "UPDATE res_company SET write_date = write_date WHERE id IN %s",
                companies._ids,
            )
        )
        rows = defaultdict(list)
        for row in self._pan_rows():
            if row["amount_currency"] and not row["rate"] and not row["excluded"]:
                raise UserError(
                    self.env._(
                        "Fill in the rate of %s.",
                        self.env["res.currency"].browse(row["currency_id"]).name,
                    )
                )
            rows[row["company_id"]].append(row)
        done = self._pan_done(companies)
        done.filtered(lambda move: move.state == "draft")._pan_take_back()
        done = done.exists().filtered(lambda move: move.state == "posted")
        entries = self.env["account.move"]
        for company in companies:
            earlier = done.filtered(lambda move, c=company: move.company_id == c)
            entries |= self._pan_entry(company, rows[company.id], earlier)
        if not entries:
            if done:
                raise UserError(
                    self.env._(
                        "Nothing changed since %s.",
                        ", ".join(done.mapped("display_name")),
                    )
                )
            raise UserError(self.env._("There is no difference to book."))
        self._compute_line_ids()
        return self._pan_show(entries)

    def _pan_entry(self, company, rows, earlier):
        own = company.currency_id
        amounts, names = defaultdict(float), {}
        for row in rows:
            difference = row["difference"]
            if not difference:
                continue
            key = row["account_id"], row["currency_id"]
            currency = self.env["res.currency"].browse(row["currency_id"])
            amounts[key] += difference
            names[key] = self.env._(
                "%(amount)s at %(rate)s",
                amount=currency.format(row["amount_currency"]),
                rate=f"{row['rate']:.6f}",
            )
            gains, losses = self.income_account_id, self.expense_account_id
            account = gains if difference > 0 else losses
            if not (gains and losses and self.journal_id):
                raise UserError(
                    self.env._("Fill in the journal and the accounts of the entry.")
                )
            amounts[account.id, own.id] -= difference
        for item in earlier.line_ids:
            amounts[item.account_id.id, item.currency_id.id] -= item.balance
        label = self.env._(
            "Unrealized currency results %s", format_date(self.env, self.date)
        )
        lines = [
            Command.create(
                {
                    "account_id": account,
                    "currency_id": currency,
                    "balance": balance,
                    "amount_currency": balance if currency == own.id else 0,
                    "name": names.get((account, currency), label),
                    "tax_ids": [Command.clear()],
                }
            )
            for (account, currency), amount in amounts.items()
            if (balance := own.round(amount))
        ]
        Move = self.env["account.move"].with_company(company)
        if not lines:
            return Move
        journal = self.journal_id or earlier.journal_id[:1]
        if company._get_violated_lock_dates(self.date, False, journal):
            raise UserError(
                self.env._(
                    "%(date)s is locked in %(company)s.",
                    date=format_date(self.env, self.date),
                    company=company.display_name,
                )
            )
        entry = Move.create(
            {
                "move_type": "entry",
                "journal_id": journal.id,
                "company_id": company.id,
                "date": self.date,
                "ref": label,
                "pan_revaluation": True,
                "line_ids": lines,
            }
        )
        entry._post(soft=False)
        return entry

    def _pan_show(self, moves):
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Currency Revaluation Entries"),
            "res_model": "account.move",
            "view_mode": "list,form",
            "views": [
                (self.env.ref("account.view_move_tree").id, "list"),
                (False, "form"),
            ],
            "domain": [("id", "in", (moves | moves.reversal_move_ids).ids)],
            "context": {"create": False},
        }

    def action_view_entries(self):
        self.ensure_one()
        return self._pan_show(self._pan_done(self._pan_companies()))

    # --- Screen ----------------------------------------------------------------------

    @api.model
    def action_open(self):
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Unrealized Currency Gains/Losses"),
            "res_model": self._name,
            "view_mode": "form",
            "res_id": self.create({}).id,
        }

    def action_print(self):
        return self.env.ref(
            "pan_accounting_currency_revaluation.action_report_pdf"
        ).report_action(self, config=False)

    def action_export(self):
        return self.env.ref(
            "pan_accounting_currency_revaluation.action_report_xlsx"
        ).report_action(self, config=False)


class PanRevaluationRate(models.TransientModel):
    _name = "pan.revaluation.rate"
    _description = "Rate of a Currency Revaluation"

    revaluation_id = fields.Many2one(
        "pan.revaluation", required=True, ondelete="cascade", index=True
    )
    currency_id = fields.Many2one("res.currency", required=True)
    company_currency_id = fields.Many2one(
        related="revaluation_id.company_currency_id", string="Per"
    )
    rate = fields.Float(digits=0)
    date = fields.Date(string="Rate Date")

    _rate = models.Constraint("CHECK(rate >= 0)", "A rate is above 0.")


class PanRevaluationLine(models.TransientModel):
    _name = "pan.revaluation.line"
    _description = "Account of a Currency Revaluation"
    _order = "sequence, id"

    revaluation_id = fields.Many2one(
        "pan.revaluation", required=True, ondelete="cascade", index=True
    )
    sequence = fields.Integer()
    company_id = fields.Many2one("res.company")
    company_currency_id = fields.Many2one(
        related="revaluation_id.company_currency_id", string="Company Currency"
    )
    account_id = fields.Many2one("account.account")
    currency_id = fields.Many2one("res.currency")
    amount_currency = fields.Monetary(string="Balance in Currency")
    rate = fields.Float(digits=0)
    booked = fields.Monetary(
        string="Booked Value", currency_field="company_currency_id"
    )
    value = fields.Monetary(
        string="Value at Closing Rate", currency_field="company_currency_id"
    )
    difference = fields.Monetary(currency_field="company_currency_id")
    excluded = fields.Boolean()

    def action_items(self):
        """The items that were open on that day"""
        self.ensure_one()
        report = self.revaluation_id
        done = report._pan_done(self.company_id)
        rows = (
            self.env["account.move.line"]
            .sudo()
            ._pan_open_on(
                report.date,
                SQL(
                    """l.company_id = %s AND l.account_id = %s AND l.currency_id = %s
                       AND l.move_id NOT IN %s""",
                    self.company_id.id,
                    self.account_id.id,
                    self.currency_id.id,
                    done._ids or (0,),
                ),
            )
        )
        own = self.company_currency_id
        ids = [
            item
            for item, foreign, booked in rows
            if not self.currency_id.is_zero(foreign) or not own.is_zero(booked)
        ]
        return {
            "type": "ir.actions.act_window",
            "name": f"{self.account_id.display_name}, {self.currency_id.name}",
            "res_model": "account.move.line",
            "view_mode": "list",
            "views": [
                (
                    self.env.ref(
                        "pan_accounting_currency_revaluation.view_move_line_open_list"
                    ).id,
                    "list",
                )
            ],
            "domain": [("id", "in", ids)],
            "context": {
                "create": False,
                "pan_revaluation_date": fields.Date.to_string(report.date),
                "pan_revaluation_rate": self.rate,
            },
        }

    def action_exclude(self):
        self._pan_set_account("no")

    def action_include(self):
        kind = self.account_id.account_type
        automatic = kind in ALWAYS or (
            self.account_id.currency_id and kind not in NEVER
        )
        self._pan_set_account(False if automatic else "yes")

    def _pan_set_account(self, value):
        self.ensure_one()
        if not self.env.user.has_group("account.group_account_user"):
            raise AccessError(self.env._("Only a bookkeeper can do this."))
        report, account = self.revaluation_id, self.account_id
        account.check_access("read")
        account.sudo().pan_revaluation = value
        report._compute_line_ids()
