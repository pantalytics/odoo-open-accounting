# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

import csv
import io
from collections import defaultdict
from datetime import timedelta

import requests

from odoo import Command, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import SQL, float_is_zero, float_round, format_date

from odoo.addons.pan_accounting.locking import wait_for

from .. import rules

ECB = "https://data-api.ecb.europa.eu/service/data/EXR/D.{code}.EUR.SP00.A"
# What still changes on a return that was filed
AFTER_FILING = {"state", "move_id", "payable_item_id"}


def cents(amount):
    return float_round(amount, precision_digits=2)


class PanOssReturn(models.Model):
    _name = "pan.oss.return"
    _description = "OSS Return"
    _inherit = ["pan.flow.fields", "mail.thread", "mail.activity.mixin"]
    _order = "date_from desc, id desc"
    _check_company_auto = True

    name = fields.Char(compute="_compute_name", store=True)
    state = fields.Selection(
        [("draft", "Draft"), ("filed", "Filed")],
        string="Status",
        default="draft",
        required=True,
        readonly=True,
        copy=False,
        tracking=True,
    )
    company_id = fields.Many2one(
        "res.company",
        required=True,
        index=True,
        default=lambda self: self._pan_registered(self.env.company),
    )
    home_country_id = fields.Many2one(
        related="company_id.account_fiscal_country_id", string="Home Country"
    )
    euro_id = fields.Many2one("res.currency", compute="_compute_euro_id")
    year = fields.Integer(required=True, default=lambda self: self._default_day().year)
    quarter = fields.Selection(
        [("1", "Q1"), ("2", "Q2"), ("3", "Q3"), ("4", "Q4")],
        required=True,
        default=lambda self: str((self._default_day().month + 2) // 3),
    )
    date_from = fields.Date(compute="_compute_dates", store=True)
    date_to = fields.Date(compute="_compute_dates", store=True)
    date_due = fields.Date(string="Due Date", compute="_compute_dates", store=True)
    reference = fields.Char(
        string="Payment Reference",
        compute="_compute_reference",
        store=True,
        readonly=False,
        copy=False,
    )
    partner_id = fields.Many2one(
        "res.partner",
        string="Tax Office",
        default=lambda self: (
            self._default_from_last("partner_id")
            or self._pan_tax_office(self._pan_registered(self.env.company))
        ),
        check_company=True,
    )
    journal_id = fields.Many2one(
        "account.journal",
        domain="[('type', '=', 'general')]",
        compute="_compute_journal_id",
        store=True,
        readonly=False,
        precompute=True,
        check_company=True,
    )
    line_ids = fields.One2many(
        "pan.oss.return.line",
        "return_id",
        string="Supplies",
        domain=[("part", "=", "supply")],
        readonly=True,
    )
    correction_ids = fields.One2many(
        "pan.oss.return.line",
        "return_id",
        string="Corrections",
        domain=[("part", "=", "correction")],
        readonly=True,
    )
    country_ids = fields.One2many(
        "pan.oss.return.country", "return_id", string="Countries", readonly=True
    )
    rate_ids = fields.One2many(
        "pan.oss.return.rate", "return_id", string="Exchange Rates"
    )
    has_rates_to_get = fields.Boolean(compute="_compute_has_rates_to_get")
    amount_due = fields.Monetary(
        string="To Pay",
        currency_field="euro_id",
        compute="_compute_amounts",
        store=True,
        tracking=True,
    )
    amount_refund = fields.Monetary(
        string="Paid Back by the Countries",
        currency_field="euro_id",
        compute="_compute_amounts",
        store=True,
    )
    threshold_year = fields.Monetary(
        string="Distance Sales This Year",
        currency_field="euro_id",
        readonly=True,
        copy=False,
        help="Distance sales and digital services to consumers in other EU countries up "
        "to the end of the quarter, without VAT. Above 10,000 euros, in this year or in "
        "the year before, they have the VAT of the country of the customer.",
    )
    threshold_last_year = fields.Monetary(
        string="Distance Sales Last Year",
        currency_field="euro_id",
        readonly=True,
        copy=False,
    )
    problems = fields.Text(readonly=True, copy=False)
    warnings = fields.Text(readonly=True, copy=False)
    date_update = fields.Datetime(string="Updated On", readonly=True, copy=False)
    move_id = fields.Many2one(
        "account.move",
        string="Entry",
        readonly=True,
        copy=False,
        index="btree_not_null",
        ondelete="restrict",
        check_company=True,
    )
    payable_item_id = fields.Many2one(
        "account.move.line", readonly=True, copy=False, index="btree_not_null"
    )
    payment_state = fields.Selection(
        [("not_paid", "Not Paid"), ("partial", "Partially Paid"), ("paid", "Paid")],
        string="Payment Status",
        compute="_compute_payment_state",
    )

    _once = models.UniqueIndex(
        "(company_id, date_from)", "There is a return for this quarter already."
    )
    _year_exists = models.Constraint(
        "CHECK(year BETWEEN 2021 AND 2100)", "The One Stop Shop started in 2021."
    )

    # --- Defaults and computes ---------------------------------------------------------

    @api.model
    def _pan_registered(self, company):
        """The company with the VAT number: Odoo makes the OSS taxes there"""
        return company.parent_ids.filtered("vat")[-1:] or company.root_id

    @api.model
    def _default_day(self):
        """A day in the quarter after the last return, or in the last one that is over"""
        company = self._pan_registered(self.env.company)
        last = self.search([("company_id", "=", company.id)], limit=1)
        if last:
            return last.date_to + timedelta(days=1)
        return rules.quarter_start(fields.Date.context_today(self)) - timedelta(days=1)

    @api.model
    def _default_from_last(self, name):
        company = self._pan_registered(self.env.company)
        return self.search([("company_id", "=", company.id)], limit=1)[name]

    @api.model
    def _pan_tax_office(self, company):
        """The one in the settings of the tax closing, when that app is there"""
        if not hasattr(company, "_pan_tax_setting"):
            return self.env["res.partner"]
        return company._pan_tax_setting("pan_tax_office_id")

    @api.depends("date_from")
    def _compute_name(self):
        for ret in self:
            ret.name = ret.date_from and f"OSS {rules.quarter_name(ret.date_from)}"

    def _compute_euro_id(self):
        self.euro_id = self.env.ref("base.EUR")

    @api.depends("year", "quarter")
    def _compute_dates(self):
        for ret in self:
            if not ret.quarter or not 2021 <= ret.year <= 2100:
                ret.date_from = ret.date_to = ret.date_due = False
                continue
            first = fields.Date.to_date(f"{ret.year}-{int(ret.quarter) * 3 - 2:02}-01")
            ret.date_from = first
            ret.date_to = rules.quarter_end(first)
            ret.date_due = rules.due_date(first)

    @api.depends("company_id.vat", "date_from")
    def _compute_reference(self):
        for ret in self.filtered(lambda r: r.state == "draft" and r.date_from):
            ret.reference = rules.return_reference(
                ret.home_country_id.code, ret.company_id.vat, ret.date_from
            )

    @api.depends("company_id")
    def _compute_journal_id(self):
        Journal = self.env["account.journal"]
        for ret in self:
            if ret.journal_id.company_id not in ret.company_id.parent_ids:
                last = self.search([("company_id", "=", ret.company_id.id)], limit=1)
                domain = Journal._check_company_domain(ret.company_id)
                ret.journal_id = last.journal_id or Journal.search(
                    [*domain, ("type", "=", "general")], limit=1
                )

    @api.depends("rate_ids.rate")
    def _compute_has_rates_to_get(self):
        for ret in self:
            ret.has_rates_to_get = any(not line.rate for line in ret.rate_ids)

    @api.depends("country_ids.balance")
    def _compute_amounts(self):
        """[GUIDE] part 5, note 13: "Negative amounts in boxes 25.1, 25.2, etc. cannot be
        taken into account." The country pays them back itself."""
        for ret in self:
            balances = ret.country_ids.mapped("balance")
            ret.amount_due = cents(sum(b for b in balances if b > 0))
            ret.amount_refund = cents(-sum(b for b in balances if b < 0))

    @api.depends("payable_item_id.amount_residual", "payable_item_id.reconciled")
    def _compute_payment_state(self):
        for ret in self:
            item = ret.sudo().payable_item_id
            if not item:
                ret.payment_state = False
            elif item.reconciled:
                ret.payment_state = "paid"
            elif item.matched_debit_ids:
                ret.payment_state = "partial"
            else:
                ret.payment_state = "not_paid"

    # --- What may change, and when -------------------------------------------------

    def _pan_flow_fields(self):
        return AFTER_FILING

    def write(self, vals):
        filed = self.filtered(lambda ret: ret.state == "filed")
        fixed = {
            name for name in vals if not name.startswith(("message_", "activity_"))
        }
        if filed and fixed - AFTER_FILING:
            raise UserError(
                self.env._("%s is filed and does not change any more.", filed[0].name)
            )
        result = super().write(vals)
        if {"year", "quarter", "company_id"} & set(vals):
            self._pan_clear()
        return result

    @api.ondelete(at_uninstall=False)
    def _unlink_except_filed(self):
        for ret in self:
            if ret.state == "filed":
                raise UserError(
                    self.env._("%s is filed. Set it back to draft first.", ret.name)
                )

    def copy_data(self, default=None):
        """There is one return for a quarter: a copy is for the next one without"""
        result = []
        for ret, vals in zip(self, super().copy_data(default), strict=True):
            last = self.search([("company_id", "=", ret.company_id.id)], limit=1)
            day = last.date_to + timedelta(days=1)
            vals.update(year=day.year, quarter=str((day.month + 2) // 3))
            result.append(vals)
        return result

    def _pan_clear(self):
        (self.line_ids | self.correction_ids).unlink()
        self.country_ids.unlink()
        self.rate_ids.unlink()
        self.write(
            {
                "date_update": False,
                "problems": False,
                "warnings": False,
                "threshold_year": 0,
                "threshold_last_year": 0,
            }
        )

    # --- The amounts, from the books ---------------------------------------------------

    def _pan_companies(self):
        """This company and its branches that have no VAT number of their own"""
        self.ensure_one()
        found = level = self.sudo().company_id
        while level := level.child_ids.filtered(lambda c: not c.vat):
            found |= level
        return found

    def _pan_docs(self, taxes):
        """The entries with OSS VAT: (id, doc_day, supply_day). A credit note is of the day
        of its invoice. [GUIDE] "The credit note should be dealt with by making a
        correction to the One Stop Shop VAT return for the period in which the supply was
        declared." """
        companies = self._pan_companies()
        return SQL(
            """
            WITH RECURSIVE doc AS (
                SELECT m.id, m.reversed_entry_id, m.pan_oss_date,
                       COALESCE(m.invoice_date, m.date) AS doc_day
                  FROM account_move m
                 WHERE m.state = 'posted'
                   AND m.company_id IN %(companies)s
                   AND m.tax_cash_basis_origin_move_id IS NULL
                   AND m.id IN (
                       SELECT l.move_id FROM account_move_line l
                        WHERE l.tax_line_id IN %(taxes)s AND l.company_id IN %(companies)s
                       UNION
                       SELECT l.move_id FROM account_move_line l
                         JOIN account_move_line_account_tax_rel r
                           ON r.account_move_line_id = l.id
                        WHERE r.account_tax_id IN %(taxes)s
                          AND l.company_id IN %(companies)s)
            ), up AS (
                SELECT id, reversed_entry_id, pan_oss_date, doc_day AS day, 0 AS depth
                  FROM doc
                UNION ALL
                SELECT up.id, m.reversed_entry_id, m.pan_oss_date,
                       COALESCE(m.invoice_date, m.date), up.depth + 1
                  FROM up JOIN account_move m ON m.id = up.reversed_entry_id
                 WHERE up.pan_oss_date IS NULL AND up.depth < 20
            ), dated AS (
                SELECT doc.id, doc.doc_day, COALESCE(top.pan_oss_date, top.day) AS supply_day
                  FROM doc JOIN (
                       SELECT DISTINCT ON (id) id, pan_oss_date, day FROM up
                        ORDER BY id, depth DESC) top ON top.id = doc.id
            )
            """,
            companies=tuple(companies.ids),
            taxes=tuple(taxes.ids),
        )

    def _pan_query(self, *parts):
        self.env.flush_all()
        self.env.cr.execute(SQL("\n").join(parts))
        return self.env.cr.fetchall()

    def _pan_rows(self, taxes):
        """This quarter: [(move, tax, currency, base per kind, VAT, {account: VAT})], where
        a kind is (goods or services, country the goods come from)"""
        docs, home = self._pan_docs(taxes), self.home_country_id
        within = SQL(
            "d.supply_day BETWEEN %s AND %s AND d.doc_day <= %s",
            self.date_from,
            self.date_to,
            self.date_to,
        )
        lines = self._pan_query(
            docs,
            SQL(
                """
                SELECT l.id, l.move_id, r.account_tax_id, l.currency_id,
                       -l.amount_currency, t.type
                  FROM dated d
                  JOIN account_move_line l ON l.move_id = d.id
                  JOIN account_move_line_account_tax_rel r ON r.account_move_line_id = l.id
                  LEFT JOIN product_product p ON p.id = l.product_id
                  LEFT JOIN product_template t ON t.id = p.product_tmpl_id
                 WHERE r.account_tax_id IN %s AND %s
                 ORDER BY l.move_id, l.id
                """,
                tuple(taxes.ids),
                within,
            ),
        )
        scopes = {tax.id: tax.tax_scope for tax in taxes}
        items = self.env["account.move.line"].sudo().browse([row[0] for row in lines])
        shipping, origins = items._pan_oss_shipping(), items._pan_oss_origins(home)
        rows = {}
        for item, move, tax, currency, amount, kind in lines:
            service = kind == "service" or not kind and scopes[tax] == "service"
            service = service and item not in shipping
            key = (
                "services" if service else "goods",
                False if service else origins.get(item, home.id),
            )
            row = rows.setdefault((move, tax, currency), (defaultdict(float), [0], {}))
            row[0][key] += float(amount)
        vat = self._pan_query(
            docs,
            SQL(
                """
                SELECT l.move_id, l.tax_line_id, l.currency_id, l.account_id,
                       -SUM(l.amount_currency), -SUM(l.balance)
                  FROM dated d JOIN account_move_line l ON l.move_id = d.id
                 WHERE l.tax_line_id IN %s AND %s
                 GROUP BY 1, 2, 3, 4 ORDER BY 1, 2, 3, 4
                """,
                tuple(taxes.ids),
                within,
            ),
        )
        for move, tax, currency, account, amount, balance in vat:
            row = rows.setdefault((move, tax, currency), (defaultdict(float), [0], {}))
            row[1][0] += float(amount)
            row[2][account] = row[2].get(account, 0) + float(balance)
        return [
            (*key, dict(bases) or {("goods", home.id): 0.0}, total[0], booked)
            for key, (bases, total, booked) in rows.items()
        ]

    def _pan_supplies(self, taxes, need):
        """{(country, supply, dispatch, rate): values of a line}"""
        found, info = {}, {tax.id: tax for tax in taxes}
        for move, tax_id, currency, bases, vat, booked in self._pan_rows(taxes):
            tax = info[tax_id]
            total, left, last = sum(bases.values()), vat, list(bases)[-1]
            for kind, base in bases.items():
                # One amount of VAT on an invoice with goods and services: by share, and
                # the last one takes what is left, so no cent gets lost.
                share = cents(vat * base / total) if total else 0.0
                share = left if kind == last else share
                left -= share
                line = found.setdefault(
                    (tax.pan_oss_country_id.id, *kind, tax.amount),
                    {
                        "base": defaultdict(float),
                        "source": defaultdict(float),
                        "booked": defaultdict(float),
                        "moves": {},
                    },
                )
                line["base"][currency] += base
                line["source"][currency] += share
                line["moves"][move] = True
                for account, amount in booked.items():
                    line["booked"][account] += amount
                booked = {}
        return [
            {
                "part": "supply",
                "quarter": self.date_from,
                "country_id": country,
                "supply": supply,
                "dispatch_country_id": dispatch,
                "rate": rate,
                "rate_type": "standard"
                if rules.is_standard(self._pan_code(country), rate, self.date_to)
                else "reduced",
                "base": self._pan_euros(line["base"], self.date_to, need),
                "vat": self._pan_euros(line["source"], self.date_to, need),
                "source": self._pan_json(line["source"]),
                "booked": self._pan_json(line["booked"]),
                "move_ids": list(line["moves"]),
            }
            for (country, supply, dispatch, rate), line in found.items()
        ]

    def _pan_corrections(self, taxes, need, too_late):
        """What the books say of an earlier quarter, less what was reported about it: a
        credit note, an invoice that came late, an entry that somebody changed.

        [GUIDE] "corrections ... must be made in a subsequent VAT return", with "the tax
        period they refer to, the Member State of consumption concerned as well as the
        total VAT amount"."""
        others = self.search(
            [("company_id", "=", self.company_id.id), ("state", "=", "filed")]
        )
        others -= self
        if others.filtered(lambda ret: ret.date_from > self.date_from):
            return []
        first = min([self.date_from, *others.mapped("date_from")])
        filed = set(others.mapped("date_from"))
        docs = self._pan_docs(taxes)
        # The books here start with the first return. What is older was reported elsewhere,
        # and only a document from after that day says something new about it.
        within = SQL(
            """d.supply_day < %s AND d.doc_day <= %s
               AND (d.supply_day >= %s OR d.doc_day >= %s)""",
            self.date_from,
            self.date_to,
            first,
            first,
        )
        source = defaultdict(lambda: defaultdict(float))
        booked = defaultdict(lambda: defaultdict(float))
        for quarter, tax_id, currency, account, amount, balance in self._pan_query(
            docs,
            SQL(
                """
                SELECT date_trunc('quarter', d.supply_day)::date, l.tax_line_id,
                       l.currency_id, l.account_id,
                       -SUM(l.amount_currency), -SUM(l.balance)
                  FROM dated d JOIN account_move_line l ON l.move_id = d.id
                 WHERE l.tax_line_id IN %s AND %s
                 GROUP BY 1, 2, 3, 4
                """,
                tuple(taxes.ids),
                within,
            ),
        ):
            key = (quarter, taxes.browse(tax_id).pan_oss_country_id.id)
            source[key][currency] += float(amount)
            booked[key][account] += float(balance)
        reported = (others.line_ids | others.correction_ids).grouped(
            lambda line: (line.quarter, line.country_id.id)
        )
        for key, lines in reported.items():
            for line in lines:
                euros = {str(self.euro_id.id): line.vat}
                for currency, amount in (line.source or euros).items():
                    source[key][int(currency)] -= amount
                for account, amount in (line.booked or {}).items():
                    booked[key][int(account)] -= amount
        today, result = fields.Date.context_today(self), []
        for key in sorted(source, key=lambda key: (key[0], key[1])):
            quarter, country = key
            if quarter not in filed and quarter >= first:
                continue  # That quarter still needs its own return.
            amounts = {
                currency: amount
                for currency, amount in source[key].items()
                if not float_is_zero(amount, precision_digits=2)
            }
            if not amounts:
                continue
            known = reported.get(key, self.env["pan.oss.return.line"]).move_ids.ids
            moves = [
                (move, day)
                for move, day in self._pan_query(
                    docs,
                    SQL(
                        """
                        SELECT DISTINCT d.id, d.doc_day
                          FROM dated d JOIN account_move_line l ON l.move_id = d.id
                         WHERE l.tax_line_id IN %s AND %s
                           AND date_trunc('quarter', d.supply_day)::date = %s
                         ORDER BY d.id
                        """,
                        tuple(
                            taxes.filtered(
                                lambda t, c=country: t.pan_oss_country_id.id == c
                            ).ids
                        )
                        or (0,),
                        within,
                        quarter,
                    ),
                )
                if move not in set(known)
            ]
            if not rules.may_correct(quarter, today):
                if any(day >= self.date_from for _move, day in moves):
                    too_late.append((quarter, country, [move for move, _day in moves]))
                continue
            result.append(
                {
                    "part": "correction",
                    "quarter": quarter,
                    "country_id": country,
                    "vat": self._pan_euros(amounts, rules.quarter_end(quarter), need),
                    "source": self._pan_json(amounts),
                    "booked": self._pan_json(booked[key]),
                    "move_ids": [move for move, _day in moves],
                }
            )
        return result

    def _pan_code(self, country_id):
        return self.env["res.country"].browse(country_id).code

    @api.model
    def _pan_json(self, amounts):
        return {
            str(key): float_round(a, precision_digits=6) for key, a in amounts.items()
        }

    # --- Euros -------------------------------------------------------------------------

    def _pan_rate(self, currency_id, day):
        """Units of a currency for one euro, or 0. A quarter keeps the rate it was filed
        with."""
        if currency_id == self.euro_id.id:
            return 1.0
        filed = self.env["pan.oss.return.rate"].search(
            [
                ("company_id", "=", self.company_id.id),
                ("return_id.state", "=", "filed"),
                ("return_id", "!=", self.id),
                ("currency_id", "=", currency_id),
                ("day", "=", day),
            ],
            limit=1,
        )
        own = self.rate_ids.filtered(
            lambda rate: rate.currency_id.id == currency_id and rate.day == day
        )
        return (filed or own).rate

    def _pan_euros(self, amounts, day, need):
        """[DIR] article 369h: the rate of the European Central Bank "for that day or, if
        there is no publication on that day, on the next day of publication" - the last day
        of the quarter. What has no rate yet is put in ``need`` and counts for nothing."""
        total = 0.0
        for currency, amount in amounts.items():
            if rate := self._pan_rate(currency, day):
                total += amount / rate
            elif not float_is_zero(amount, precision_digits=2):
                need.add((currency, day))
        return cents(total)

    def action_get_rates(self):
        """[ECB] publishes them for everybody. Nothing about the company is sent."""
        for ret in self:
            for line in ret.rate_ids.filtered(lambda line: not line.rate):
                rate, day = ret._pan_ask_ecb(line.currency_id.name, line.day)
                line.with_context(pan_oss_updating=True).write(
                    {"rate": rate, "published": day}
                )
            ret._pan_update()

    @api.model
    def _pan_ask_ecb(self, code, day):
        """(rate, day of publication) of the first publication on or after a day"""
        try:
            answer = requests.get(
                ECB.format(code=code),
                params={
                    "startPeriod": day.isoformat(),
                    "endPeriod": (day + timedelta(days=10)).isoformat(),
                    "format": "csvdata",
                },
                timeout=20,
            )
            answer.raise_for_status()
            rows = sorted(
                (row["TIME_PERIOD"], float(row["OBS_VALUE"]))
                for row in csv.DictReader(io.StringIO(answer.text))
                if row["OBS_VALUE"]
            )
        except (requests.RequestException, KeyError, ValueError) as error:
            raise UserError(
                self.env._(
                    "The European Central Bank did not give a rate. Try again, or fill in "
                    "the rate of %(currency)s on %(day)s yourself.",
                    currency=code,
                    day=format_date(self.env, day),
                )
            ) from error
        if not rows:
            raise UserError(
                self.env._(
                    "The European Central Bank has no rate for %(currency)s on %(day)s.",
                    currency=code,
                    day=format_date(self.env, day),
                )
            )
        return rows[0][1], fields.Date.to_date(rows[0][0])

    # --- Update ------------------------------------------------------------------------

    def _pan_values(self):
        """All that this return says now: lines, rates it lacks, problems and warnings"""
        self.ensure_one()
        taxes = self.env["account.tax"]._pan_oss_taxes(self._pan_companies())
        placed = taxes.filtered("pan_oss_country_id")
        need, too_late, lines = set(), [], []
        if placed:
            lines = self._pan_supplies(placed, need)
            lines += self._pan_corrections(placed, need, too_late)
        company_currency = self.company_id.currency_id
        if not self._pan_rate(company_currency.id, self.date_to) and lines:
            need.add((company_currency.id, self.date_to))
        names = {
            country.id: country.name
            for country in self.env["res.country"].browse(
                {line["country_id"] for line in lines}
            )
        }
        lines.sort(
            key=lambda line: (
                line["part"] != "supply",
                line["quarter"],
                names[line["country_id"]],
                line.get("supply") or "",
                line.get("dispatch_country_id") != self.home_country_id.id,
                line.get("dispatch_country_id") or 0,
                -line.get("rate", 0),
            )
        )
        return {"lines": lines, "need": need, "late": too_late, "taxes": taxes}

    def action_update(self):
        self.check_access("write")
        self._pan_update()

    def _pan_update(self):
        for ret in self.with_context(pan_oss_updating=True):
            if ret.state != "draft":
                raise UserError(
                    self.env._("%s is filed and does not change any more.", ret.name)
                )
            values = ret._pan_values()
            (ret.line_ids | ret.correction_ids).unlink()
            ret.country_ids.unlink()
            ret.rate_ids.filtered(lambda rate: not rate.rate).unlink()
            self.env["pan.oss.return.line"].create(
                [
                    {
                        **line,
                        "return_id": ret.id,
                        "move_ids": [Command.set(line["move_ids"])],
                    }
                    for line in values["lines"]
                ]
            )
            self.env["pan.oss.return.rate"].create(
                [
                    {"return_id": ret.id, "currency_id": currency, "day": day}
                    for currency, day in sorted(values["need"])
                ]
            )
            self.env["pan.oss.return.country"].create(
                [{"return_id": ret.id, **row} for row in ret._pan_per_country(values)]
            )
            ret.write(
                {
                    **ret._pan_threshold(),
                    "problems": "\n".join(ret._pan_problems(values)) or False,
                    "date_update": fields.Datetime.now(),
                }
            )
            ret.warnings = "\n".join(ret._pan_warnings(values)) or False

    @api.model
    def _pan_per_country(self, values):
        rows = {}
        for line in values["lines"]:
            row = rows.setdefault(
                line["country_id"], {"supply": 0.0, "correction": 0.0}
            )
            row[line["part"]] += line["vat"]
        countries = self.env["res.country"].browse(rows).sorted("name")
        return [
            {
                "country_id": country.id,
                "supply_vat": cents(rows[country.id]["supply"]),
                "correction_vat": cents(rows[country.id]["correction"]),
                "balance": cents(sum(rows[country.id].values())),
            }
            for country in countries
        ]

    def _pan_is_up_to_date(self, values):
        def summary(line, moves):
            return (
                line["part"],
                line["quarter"],
                int(line["country_id"] or 0),
                line.get("supply") or "",
                int(line.get("dispatch_country_id") or 0),
                f"{line.get('rate') or 0:.2f}",
                f"{line.get('base') or 0:.2f}",
                f"{line['vat'] or 0:.2f}",
                tuple(sorted(moves)),
            )

        names = ("part", "quarter", "supply", "rate", "base", "vat")
        now = [
            summary(
                {
                    **{name: line[name] for name in names},
                    "country_id": line.country_id.id,
                    "dispatch_country_id": line.dispatch_country_id.id,
                },
                line.sudo().move_ids.ids,
            )
            for line in self.line_ids | self.correction_ids
        ]
        wanted = [summary(line, line["move_ids"]) for line in values["lines"]]
        return sorted(now) == sorted(wanted)

    # --- Filed -------------------------------------------------------------------------

    def action_file(self):
        self.check_access("write")
        for ret in self:
            # Two people who press it at the same time make one entry.
            returns = self.search([("company_id", "=", ret.company_id.id)])
            wait_for(returns)
            if ret.state != "draft":
                raise UserError(self.env._("%s is filed already.", ret.name))
            # [GUIDE] "may not submit the One Stop Shop VAT return before the end of the
            # return period"
            if fields.Date.context_today(ret) <= ret.date_to:
                raise UserError(
                    self.env._(
                        "%(return)s can be filed after %(day)s.",
                        day=format_date(self.env, ret.date_to),
                        **{"return": ret.name},
                    )
                )
            earlier = returns.filtered(
                lambda r, ret=ret: r.state == "draft" and r.date_from < ret.date_from
            )
            if earlier:
                raise UserError(self.env._("File %s first.", earlier[-1].name))
            values = ret._pan_values()
            if not ret.date_update or not ret._pan_is_up_to_date(values):
                raise UserError(self.env._("Entries changed. Press Update."))
            if problems := ret._pan_problems(values):
                raise UserError("\n".join(problems))
            ret._pan_make_entry()
            ret.sudo().state = "filed"

    def action_draft(self):
        """For who pressed the button by mistake: the tax office takes a return once"""
        self.check_access("write")
        for ret in self:
            returns = self.search([("company_id", "=", ret.company_id.id)])
            wait_for(returns)
            later = returns.filtered(
                lambda r, ret=ret: r.state == "filed" and r.date_from > ret.date_from
            )
            if later:
                raise UserError(
                    self.env._("Set %s back to draft first.", later[0].name)
                )
            item = ret.payable_item_id
            if item.matched_debit_ids or item.matched_credit_ids:
                raise UserError(
                    self.env._("Unreconcile the payment of %s first.", ret.name)
                )
            move = ret.move_id
            ret.sudo().write(
                {"state": "draft", "move_id": False, "payable_item_id": False}
            )
            move.with_context(pan_oss_undo=True)._pan_take_back(ret.company_id)

    def _pan_oss_accounts(self):
        """(payable, receivable) of the OSS tax groups"""
        taxes = self.env["account.tax"]._pan_oss_taxes(self._pan_companies())
        groups = taxes.tax_group_id.with_company(self.company_id)
        payable = groups.tax_payable_account_id[:1]
        receivable = groups.tax_receivable_account_id[:1]
        if not payable or not receivable:
            raise UserError(
                self.env._(
                    "Fill in the Tax Payable and the Tax Receivable Account on the tax "
                    "groups of the OSS taxes."
                )
            )
        for account in payable | receivable:
            if not account.reconcile and account.account_type not in (
                "asset_cash",
                "liability_credit_card",
                "off_balance",
            ):
                account.reconcile = True
        return payable, receivable

    def _pan_entry_day(self):
        lock = self.company_id._get_user_fiscal_lock_date(self.journal_id)
        return max(self.date_to, lock + timedelta(days=1) if lock.year < 9999 else lock)

    def _pan_make_entry(self):
        """From the VAT accounts to what is owed for the return. In another currency the
        return has the rate of the last day of the quarter, and the books that of the
        invoice: the difference is an exchange difference."""
        self.ensure_one()
        company, currency = self.company_id, self.company_id.currency_id
        rate = self._pan_rate(currency.id, self.date_to) or 1.0
        office = self.partner_id or self._pan_tax_office(company)
        items = []

        def add(account, balance, name, euros=None):
            balance = currency.round(balance)
            if currency.is_zero(balance) and not euros:
                return
            values = {
                "account_id": account.id,
                "balance": balance,
                "name": name,
                "tax_ids": [Command.clear()],
            }
            if euros is not None:
                values["partner_id"] = office.id
                values["date_maturity"] = self.date_due
                if currency != self.euro_id:
                    self.euro_id.sudo().active = True
                    values.update(currency_id=self.euro_id.id, amount_currency=euros)
            items.append(values)

        booked = defaultdict(float)
        for line in self.line_ids | self.correction_ids:
            for account, amount in (line.booked or {}).items():
                booked[int(account)] += amount
        Account = self.env["account.account"].sudo()
        for account, amount in sorted(booked.items()):
            add(Account.browse(account), amount, self.name)
        if self.amount_due or self.amount_refund:
            payable, receivable = self.sudo()._pan_oss_accounts()
            if self.amount_due:
                due = self.amount_due
                add(payable, -due * rate, self.reference or self.name, -due)
            for row in self.country_ids.filtered(lambda row: row.balance < 0):
                name = f"{self.name} {row.country_id.name}"
                add(receivable, -row.balance * rate, name, -row.balance)
        if not items:
            return
        left = -sum(item["balance"] for item in items)
        if not currency.is_zero(left):
            account = (
                company.expense_currency_exchange_account_id
                if left > 0
                else company.income_currency_exchange_account_id
            )
            if not account:
                raise UserError(
                    self.env._(
                        "Fill in the accounts for exchange differences in the Settings."
                    )
                )
            add(account, left, self.env._("Exchange Difference"))
        move = (
            self.env["account.move"]
            .with_company(company)
            .create(
                {
                    "move_type": "entry",
                    "journal_id": self.journal_id.id,
                    "company_id": company.id,
                    "date": self._pan_entry_day(),
                    "ref": self.reference or self.name,
                    "line_ids": [Command.create(values) for values in items],
                }
            )
        )
        move._post(soft=False)
        self.sudo().move_id = move
        if self.amount_due:
            self.sudo().payable_item_id = move.line_ids.filtered(
                lambda item: (
                    item.date_maturity
                    and item.account_id == payable
                    and item.balance < 0
                )
            )[:1]

    def action_view_entry(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "res_model": "account.move",
            "view_mode": "form",
            "res_id": self.move_id.id,
        }

    def action_view_moves(self):
        self.ensure_one()
        lines = self.line_ids | self.correction_ids
        return {
            "type": "ir.actions.act_window",
            "name": self.name,
            "res_model": "account.move",
            "view_mode": "list,form",
            "views": [
                (self.env.ref("account.view_move_tree").id, "list"),
                (False, "form"),
            ],
            "domain": [("id", "in", lines.move_ids.ids)],
            "context": {"create": False},
        }

    # --- What the reports print -----------------------------------------------------------

    def _pan_boxes(self):
        """The parts of annex 3 of the [GUIDE], with their lines: what the tax offices ask"""
        self.ensure_one()
        home = self.home_country_id
        services = self.line_ids.filtered(lambda line: line.supply == "services")
        goods = self.line_ids - services
        from_home = goods.filtered(lambda line: line.dispatch_country_id == home)
        return [
            ("2a", self.env._("Services"), services),
            ("2b", self.env._("Goods dispatched from %s", home.name), from_home),
            (
                "2d",
                self.env._("Goods dispatched from another member state"),
                goods - from_home,
            ),
        ]
