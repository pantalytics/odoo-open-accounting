# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from bisect import bisect_right
from collections import defaultdict

from odoo import Command, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import SQL, format_date, formatLang

RESULT = (
    "income",
    "income_other",
    "expense",
    "expense_direct_cost",
    "expense_depreciation",
    "expense_other",
)
EQUITY = ("equity", "equity_unaffected")
# What two companies of the group have on each other. Not the bank, the VAT, and what was
# bought to keep: those are there for the group too.
MUTUAL = (
    "asset_receivable",
    "liability_payable",
    "income",
    "income_other",
    "expense",
    "expense_direct_cost",
    "expense_other",
)


class Rates:
    """The rate of any day, as res.currency gives it, in one query for each currency"""

    def __init__(self, env, company, target):
        self.env, self.root, self.target = env, company.root_id, target
        self.found = {}

    def _all(self, currency):
        if currency not in self.found:
            rates = (
                self.env["res.currency.rate"]
                .sudo()
                .search_read(
                    [
                        ("currency_id", "=", currency.id),
                        ("company_id", "in", (False, self.root.id)),
                    ],
                    ["name", "rate", "company_id"],
                    order="name",
                )
            )
            # Those of the company go before those for all companies
            self.found[currency] = [
                [
                    (rate["name"], rate["rate"])
                    for rate in rates
                    if own == bool(rate["company_id"])
                ]
                for own in (True, False)
            ]
        return self.found[currency]

    def _of(self, currency, day):
        rates = self._all(currency)
        for some in rates:
            if number := bisect_right(some, day, key=lambda rate: rate[0]):
                return some[number - 1][1]
        return next((some[0][1] for some in rates if some), 1.0)

    def known(self, currency, day):
        """A currency without rates is the one that the others are counted in: that of
        the company, or the only one."""
        if any(some and some[0][0] <= day for some in self._all(currency)):
            return True
        others = self.env["res.currency"].search([("id", "!=", currency.id)])
        return currency == self.root.currency_id or all(map(self._all_any, others))

    def _all_any(self, currency):
        return any(self._all(currency))

    def get(self, currency, day):
        """What one unit was worth on a day"""
        if currency == self.target:
            return 1.0
        return self._of(self.target, day) / self._of(currency, day)


class ResCompany(models.Model):
    _inherit = "res.company"

    def _pan_every(self):
        """To choose from all companies of the user, and not only from the ticked ones"""
        if self.env.context.get("pan_every_company"):
            return self.with_context(allowed_company_ids=self.env.user.company_ids.ids)
        return self

    @api.model
    def web_name_search(self, name, specification, domain=None, **kwargs):
        return super(ResCompany, self._pan_every()).web_name_search(
            name, specification, domain, **kwargs
        )

    @api.model
    def web_search_read(self, domain, specification, **kwargs):
        return super(ResCompany, self._pan_every()).web_search_read(
            domain, specification, **kwargs
        )


class PanConsolidation(models.TransientModel):
    _name = "pan.consolidation"
    _description = "Consolidated Reports"

    company_id = fields.Many2one(
        "res.company",
        string="Rates Of",
        required=True,
        default=lambda self: self.env.company,
    )
    currency_id = fields.Many2one(
        "res.currency", required=True, default=lambda self: self.env.company.currency_id
    )
    company_ids = fields.Many2many(
        "res.company",
        string="Companies",
        required=True,
        default=lambda self: self._pan_default_companies(),
    )
    date_from = fields.Date(
        string="From", required=True, default=lambda self: self._pan_period()[0]
    )
    date_to = fields.Date(
        string="To", required=True, default=lambda self: self._pan_period()[1]
    )
    eliminate_partners = fields.Boolean(
        string="Eliminate Between Companies", default=True
    )
    line_ids = fields.One2many("pan.consolidation.line", "report_id")
    html = fields.Html(compute="_compute_html", sanitize=False)

    @api.model
    def _pan_default_companies(self):
        """Those that are selected. One company is no group: then all of the user."""

        def main(companies):
            return companies.filtered(lambda c: c.parent_id not in companies)

        chosen = main(self.env.companies)
        return chosen if len(chosen) > 1 else main(self.env.user.company_ids)

    def _pan_all_companies(self):
        """With every company of the user selected, whatever is ticked in the company
        menu: the chosen ones that are not ticked would be left out without a word."""
        companies = self.env.companies | self.env.user.company_ids
        if companies == self.env.companies:
            return self
        if self.ids:
            self.invalidate_recordset(["company_ids"])
        return self.with_context(allowed_company_ids=companies.ids)

    # The browser always sends the ticked companies along

    def web_read(self, specification):
        return super(PanConsolidation, self._pan_all_companies()).web_read(
            specification
        )

    def web_save(self, vals, specification, next_id=None):
        return super(PanConsolidation, self._pan_all_companies()).web_save(
            vals, specification, next_id=next_id
        )

    def onchange(self, values, field_names, fields_spec):
        return super(PanConsolidation, self._pan_all_companies()).onchange(
            values, field_names, fields_spec
        )

    @api.model
    def _pan_period(self):
        """The fiscal year up to the last month that is over"""
        day = fields.Date.subtract(
            fields.Date.start_of(fields.Date.context_today(self), "month"), days=1
        )
        return self.env.company.compute_fiscalyear_dates(day)["date_from"], day

    @api.depends("date_to")
    def _compute_display_name(self):
        for report in self:
            day = format_date(self.env, report.date_to) if report.date_to else ""
            report.display_name = self.env._("Consolidated Reports %s", day)

    @api.depends(
        "company_id",
        "currency_id",
        "company_ids",
        "date_from",
        "date_to",
        "eliminate_partners",
    )
    def _compute_html(self):
        for report in self._pan_all_companies():
            values = {"report": report, "error": False, "data": None}
            try:
                values["data"] = report._pan_data()
            except UserError as error:
                values["error"] = str(error)
            report.html = self.env["ir.qweb"]._render(
                "pan_accounting_consolidation.tables", values
            )

    # --- Amounts ---------------------------------------------------------------------

    def _pan_groups(self):
        """{company: the company with its branches}. A branch that was chosen itself has a
        column of its own."""
        self.ensure_one()
        if not (
            self.date_from and self.date_to and self.currency_id and self.company_id
        ):
            raise UserError(
                self.env._("Fill in the period, the currency and the companies.")
            )
        if self.date_from > self.date_to:
            raise UserError(self.env._("The first day is after the last day."))
        chosen = self.company_ids._origin
        if not chosen:
            raise UserError(
                self.env._("Fill in the period, the currency and the companies.")
            )
        family = self.env["res.company"].sudo().search([("id", "child_of", chosen.ids)])
        missing = (family | self.company_id) - self.env.user.company_ids
        if missing and not self.env.su:
            raise UserError(
                self.env._(
                    "You have no access to %s.",
                    ", ".join(missing.sudo().mapped("name")),
                )
            )
        groups = {company: self.env["res.company"] for company in chosen}
        for company in family.sudo(False):
            above = company
            while above not in chosen:
                above = above.parent_id
            groups[above] |= company
        return groups

    def _pan_query(self, companies, key, where=SQL("TRUE")):
        """Sums of the posted items up to the last day. Mutual: with another company of the
        group as partner. A realized exchange difference between them is a result of the
        group as well, so it is not."""
        for model in (
            "account.move.line",
            "account.account",
            "account.partial.reconcile",
            "res.partner",
            "res.company",
        ):
            self.env[model].flush_model()
        partners = companies.sudo().partner_id.commercial_partner_id
        mutual = SQL(
            """(a.account_type IN %s AND p.commercial_partner_id IN %s
                AND p.commercial_partner_id != own.commercial_partner_id
                AND (a.account_type IN ('asset_receivable', 'liability_payable')
                     OR NOT EXISTS (SELECT 1 FROM account_partial_reconcile r
                                     WHERE r.exchange_move_id = l.move_id)))""",
            MUTUAL,
            partners._ids or (0,),
        )
        return self.env.execute_query(
            SQL(
                """
                SELECT %(key)s, SUM(balance)
                  FROM (SELECT l.id, l.company_id, l.account_id, a.account_type, l.balance,
                               COALESCE(a.pan_eliminate, FALSE)
                               OR (%(partners)s AND COALESCE(%(mutual)s, FALSE)) AS eliminated,
                               a.account_type IN %(result)s
                               AND l.date < %(date_from)s AS earlier,
                               CASE WHEN a.account_type IN %(daily)s THEN l.date END AS day
                          FROM account_move_line l
                          JOIN account_account a ON a.id = l.account_id
                          JOIN res_company c ON c.id = l.company_id
                          JOIN res_partner own ON own.id = c.partner_id
                     LEFT JOIN res_partner p ON p.id = l.partner_id
                         WHERE l.parent_state = 'posted' AND l.date <= %(date_to)s
                           AND l.company_id IN %(companies)s
                           AND a.account_type != 'off_balance'
                       ) items
                 WHERE %(where)s
              GROUP BY %(key)s
                """,
                key=key,
                where=where,
                partners=self.eliminate_partners,
                mutual=mutual,
                result=RESULT,
                daily=RESULT + EQUITY,
                date_from=self.date_from,
                date_to=self.date_to,
                companies=companies._ids,
            )
        )

    def _pan_accounts(self):
        """[{company, account, type, eliminated, earlier, balance, amount}]: the balance in
        the currency of the company, and in the one of the report. Results and equity go
        at the rate of the day of each entry, all else at the closing rate. So a year is
        the sum of its months, and what was the result of a period is, a period later, the
        same amount in the equity."""
        companies = self.env["res.company"].union(*self._pan_groups().values())
        rates = Rates(self.env, self.company_id, self.currency_id)
        currencies = companies.currency_id | self.currency_id
        for currency in currencies if len(currencies) > 1 else ():
            if not rates.known(currency, self.date_to):
                raise UserError(
                    self.env._(
                        "There is no rate of %(currency)s on %(date)s.",
                        currency=currency.name,
                        date=format_date(self.env, self.date_to),
                    )
                )
        sums = defaultdict(lambda: [0.0, 0.0])
        key = SQL("company_id, account_id, account_type, eliminated, earlier, day")
        for (
            company,
            account,
            kind,
            eliminated,
            earlier,
            day,
            balance,
        ) in self._pan_query(companies, key):
            currency = self.env["res.company"].browse(company).currency_id
            total = sums[company, account, kind, eliminated, earlier]
            total[0] += float(balance)
            total[1] += float(balance) * rates.get(currency, day or self.date_to)
        names = ("company_id", "account_id", "kind", "eliminated", "earlier")
        rows = []
        for keys, (balance, amount) in sums.items():
            row = dict(zip(names, keys, strict=True))
            currency = self.env["res.company"].browse(row["company_id"]).currency_id
            row["balance"] = currency.round(balance)
            row["amount"] = self.currency_id.round(amount)
            if row["balance"] or row["amount"]:
                rows.append(row)
        return rows

    def _pan_data(self):
        """The columns and the rows of both reports. In each column what is owned is equal
        to what is owed and the equity."""
        self = self._pan_all_companies()  # noqa: PLW0642
        groups = self._pan_groups()
        column_of = {
            branch.id: company.id
            for company, family in groups.items()
            for branch in family
        }
        columns = [(company.id, company.name) for company in groups]
        columns += [("out", self.env._("Eliminations")), ("all", self.env._("Group"))]
        # {row: {column: debit less credit}}
        sums = defaultdict(lambda: defaultdict(float))
        for row in self._pan_accounts():
            kind = row["kind"]
            if row["earlier"] or kind == "equity_unaffected":
                kind = "earlier"
            column = column_of[row["company_id"]]
            sums[kind][column] += row["amount"]
            if row["eliminated"]:
                sums[kind]["out"] -= row["amount"]
        for column in [key for key, _name in columns[:-1]]:
            rest = -sum(amounts[column] for amounts in sums.values())
            sums["elimination" if column == "out" else "translation"][column] = rest
        for amounts in sums.values():
            amounts["all"] = sum(amounts.values())

        def line(name, sign, *kinds, level=0):
            amounts = {
                key: self.currency_id.round(
                    sign * sum(sums[kind][key] for kind in kinds)
                )
                for key, _name in columns
            }
            return {"name": name, "amounts": amounts, "level": level}

        _ = self.env._
        gross = ("income", "expense_direct_cost")
        operating = (*gross, "expense", "expense_depreciation")
        assets = (
            (_("Bank and Cash"), "asset_cash"),
            (_("Receivables"), "asset_receivable"),
            (_("Other Current Assets"), "asset_current"),
            (_("Prepayments"), "asset_prepayments"),
            (_("Fixed Assets"), "asset_fixed"),
            (_("Non-current Assets"), "asset_non_current"),
        )
        liabilities = (
            (_("Payables"), "liability_payable"),
            (_("Credit Cards"), "liability_credit_card"),
            (_("Other Current Liabilities"), "liability_current"),
            (_("Non-current Liabilities"), "liability_non_current"),
        )
        equity = (
            (_("Equity"), "equity"),
            (_("Results of Earlier Periods"), "earlier"),
            (_("Result of the Period"), *RESULT),
            (_("Translation Difference"), "translation"),
            (_("Elimination Difference"), "elimination"),
        )

        def section(rows, sign, total):
            kinds = [kind for _name, *some in rows for kind in some]
            return [line(name, sign, *some) for name, *some in rows] + [
                line(total, sign, *kinds, level=1)
            ]

        owed = [kind for _name, *some in liabilities + equity for kind in some]
        return {
            "columns": columns,
            "reports": [
                {
                    "title": _("Profit and Loss"),
                    "period": f"{format_date(self.env, self.date_from)} - {format_date(self.env, self.date_to)}",
                    "rows": [
                        line(_("Revenue"), -1, "income"),
                        line(_("Cost of Revenue"), 1, "expense_direct_cost"),
                        line(_("Gross Profit"), -1, *gross, level=1),
                        line(_("Operating Expenses"), 1, "expense"),
                        line(_("Depreciation"), 1, "expense_depreciation"),
                        line(_("Operating Income"), -1, *operating, level=1),
                        line(_("Other Income"), -1, "income_other"),
                        line(_("Other Expenses"), 1, "expense_other"),
                        line(_("Net Profit"), -1, *RESULT, level=1),
                    ],
                },
                {
                    "title": _("Balance Sheet"),
                    "period": format_date(self.env, self.date_to),
                    "rows": [
                        *section(assets, 1, _("Total Assets")),
                        *section(liabilities, -1, _("Total Liabilities")),
                        *section(equity, -1, _("Total Equity")),
                        line(_("Total Liabilities and Equity"), -1, *owed, level=1),
                    ],
                },
            ],
        }

    def _pan_format(self, amount):
        return formatLang(self.env, amount, digits=self.currency_id.decimal_places)

    # --- Screen ----------------------------------------------------------------------

    @api.model
    def action_open(self):
        chosen = Command.set(self._pan_default_companies().ids)
        self = self._pan_all_companies()  # noqa: PLW0642
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Consolidated Reports"),
            "res_model": self._name,
            "view_mode": "form",
            "res_id": self.create({"company_ids": [chosen]}).id,
        }

    def action_accounts(self):
        """The accounts behind the figures, each in the currency of its company too"""
        self.ensure_one()
        self = self._pan_all_companies()  # noqa: PLW0642
        self.line_ids = [Command.clear()] + [
            Command.create(row) for row in self._pan_accounts()
        ]
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Accounts"),
            "res_model": "pan.consolidation.line",
            "view_mode": "list",
            "domain": [("report_id", "=", self.id)],
            "context": {
                "create": False,
                "search_default_group_kind": 1,
            },
        }

    def action_print(self):
        self = self._pan_all_companies()  # noqa: PLW0642
        self._pan_data()
        return self.env.ref(
            "pan_accounting_consolidation.action_report_pdf"
        ).report_action(self, config=False)

    def action_export(self):
        self = self._pan_all_companies()  # noqa: PLW0642
        self._pan_data()
        return self.env.ref(
            "pan_accounting_consolidation.action_report_xlsx"
        ).report_action(self, config=False)


class PanConsolidationLine(models.TransientModel):
    _name = "pan.consolidation.line"
    _description = "Account in Consolidated Reports"
    _order = "kind, account_id, company_id, earlier, eliminated"

    report_id = fields.Many2one(
        "pan.consolidation", required=True, ondelete="cascade", index=True
    )
    company_id = fields.Many2one("res.company")
    account_id = fields.Many2one("account.account")
    kind = fields.Selection(
        selection=lambda self: (
            self.env["account.account"]
            ._fields["account_type"]
            ._description_selection(self.env)
        ),
        string="Type",
    )
    earlier = fields.Boolean(string="Earlier Period")
    eliminated = fields.Boolean()
    company_currency_id = fields.Many2one(
        related="company_id.currency_id", string="Company Currency"
    )
    currency_id = fields.Many2one(related="report_id.currency_id")
    balance = fields.Monetary(
        string="Balance in Company Currency", currency_field="company_currency_id"
    )
    amount = fields.Monetary(string="Balance")

    def action_items(self):
        self.ensure_one()
        if self.company_id not in self.env.companies:
            raise UserError(
                self.env._(
                    "Select %s in the company menu too.", self.company_id.sudo().name
                )
            )
        report = self.report_id._pan_all_companies()
        account = self.account_id.with_env(report.env)
        companies = self.env["res.company"].union(*report._pan_groups().values())
        ids = report._pan_query(
            companies,
            SQL("id"),
            SQL(
                "company_id = %s AND account_id = %s AND eliminated = %s AND earlier = %s",
                self.company_id.id,
                self.account_id.id,
                self.eliminated,
                self.earlier,
            ),
        )
        return {
            "type": "ir.actions.act_window",
            "name": account.display_name,
            "res_model": "account.move.line",
            "view_mode": "list,form",
            "views": [
                (self.env.ref("account.view_move_line_tree").id, "list"),
                (False, "form"),
            ],
            "domain": [("id", "in", [row[0] for row in ids])],
            "context": {"create": False},
        }
