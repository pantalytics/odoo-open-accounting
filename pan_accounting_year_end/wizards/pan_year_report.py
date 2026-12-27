# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError, ValidationError
from odoo.tools import SQL, format_date
from odoo.tools.misc import formatLang

# {code: method that makes the sheets}. The order is the order in the file.
SHEETS = {
    "balance_sheet": "_pan_sheet_balance_sheet",
    "profit_loss": "_pan_sheet_profit_loss",
    "trial_balance": "_pan_sheet_trial_balance",
    "equity": "_pan_sheet_equity",
    "assets": "_pan_sheet_assets",
    "receivable": "_pan_sheet_receivable",
    "payable": "_pan_sheet_payable",
    "specification": "_pan_sheet_specification",
    "vat": "_pan_sheet_vat",
}
# The PDF program stops at some thousands of rows, and nobody reads them on paper. An
# account of the statements is never left out: there are not that many.
SHOWN = 200
STATEMENTS = ("balance_sheet", "profit_loss", "trial_balance")


class PanYearReport(models.TransientModel):
    """The reports an accountant asks for at year end. Each one is a list of blocks: a
    title, columns and rows. The PDF, the screen and the XLSX show the same blocks."""

    _name = "pan.year.report"
    _description = "Year-End Report"

    report = fields.Selection(
        [
            ("all", "Whole File"),
            ("trial_balance", "Trial Balance with Last Year"),
            ("equity", "Equity"),
            ("assets", "Fixed Assets"),
            ("receivable", "Open Receivables"),
            ("payable", "Open Payables"),
            ("specification", "Specification of Accounts"),
            ("vat", "Turnover and VAT Returns"),
        ],
        required=True,
        default="all",
    )
    company_ids = fields.Many2many(
        "res.company",
        string="Companies",
        required=True,
        default=lambda self: self.env.companies.filtered(
            lambda company: self.env.company in company.sudo().parent_ids
        ),
        domain=lambda self: [("id", "in", self.env.user.company_ids.ids)],
    )
    currency_id = fields.Many2one("res.currency", compute="_compute_currency_id")
    date_to = fields.Date(
        string="End Date",
        required=True,
        default=lambda self: self.env.company._pan_fiscal_year(
            fields.Date.context_today(self), -1
        )["date_to"],
    )
    date_from = fields.Date(string="Start of the Fiscal Year", compute="_compute_dates")
    compare_from = fields.Date(compute="_compute_dates")
    compare_to = fields.Date(compute="_compute_dates")
    account_ids = fields.Many2many("account.account", string="Accounts")
    show_items = fields.Boolean(string="Show Items", default=True)

    @api.depends("company_ids")
    def _compute_currency_id(self):
        for report in self:
            report.currency_id = report.company_ids[:1].currency_id

    @api.depends("date_to", "company_ids")
    def _compute_dates(self):
        for report in self:
            company = report.company_ids[:1]._origin or self.env.company
            if not report.date_to:
                report.date_from = report.compare_from = report.compare_to = False
                continue
            year = company._pan_fiscal_year(report.date_to)
            before = company._pan_fiscal_year(report.date_to, -1)
            report.date_from = year["date_from"]
            report.compare_from = before["date_from"]
            report.compare_to = before["date_to"]

    @api.depends("report", "date_to")
    def _compute_display_name(self):
        names = dict(self._fields["report"]._description_selection(self.env))
        for report in self:
            report.display_name = f"{names.get(report.report)} {report.date_to or ''}"

    @api.constrains("company_ids")
    def _check_company_ids(self):
        for report in self:
            companies = report.company_ids
            if companies - self.env.user.company_ids:
                raise ValidationError(self.env._("Choose your own companies."))
            if len(companies.currency_id) > 1:
                raise ValidationError(
                    self.env._(
                        "These companies have different currencies. Use Consolidation."
                    )
                )

    # --- Buttons ------------------------------------------------------------------------

    def _pan_print(self, name):
        self.ensure_one()
        return self.env.ref(f"pan_accounting_year_end.{name}").report_action(
            self, config=False
        )

    def action_view(self):
        return self._pan_print("action_report_html")

    def action_pdf(self):
        return self._pan_print("action_report_pdf")

    def action_xlsx(self):
        return self._pan_print("action_report_xlsx")

    # --- Sheets -------------------------------------------------------------------------

    def _pan_sheets(self):
        """:return: [dict] with name, title and blocks. A block is a dict with title,
        columns [(name, type)] and rows [(kind, cells)]. A type is text, money or date, a
        kind is line, section, total or alert."""
        self.ensure_one()
        if not self.env.user.has_group("account.group_account_readonly"):
            raise AccessError(self.env._("These reports are for Accounting."))
        if self.company_ids - self.env.user.company_ids:
            raise AccessError(self.env._("Choose your own companies."))
        starts = {
            company._pan_fiscal_year(self.date_to)["date_from"]
            for company in self.company_ids
        }
        if len(starts) > 1:
            raise UserError(
                self.env._("The fiscal years of these companies are not the same.")
            )
        self.env.flush_all()
        codes = SHEETS if self.report == "all" else [self.report]
        sheets = [(code, getattr(self, SHEETS[code])()) for code in codes]
        return [{**sheet, "code": code} for code, sheet in sheets if sheet]

    def _pan_shown_rows(self, page, block):
        """The rows for the PDF and the screen. The totals are always there, over
        everything; the Excel file has every row."""
        rows = block["rows"]
        if page["code"] in STATEMENTS:
            return rows
        ends = ("total", "alert")
        places = [i for i, row in enumerate(rows) if row[0] not in ends]
        if len(places) <= SHOWN:
            return rows
        cut = places[SHOWN]
        left = sum(row[0] in ("line", "item") for row in rows[cut:])
        more = self.env._("and %s more, see the Excel file", left)
        kept = [row for row in rows[cut:] if row[0] in ends]
        return [*rows[:cut], ("more", [more]), *kept]

    def _pan_period(self):
        return " - ".join(
            format_date(self.env, day) for day in (self.date_from, self.date_to)
        )

    def _pan_cell(self, value, kind):
        """A cell as text, for the PDF"""
        if value is None or value is False:
            return ""
        if kind == "money":
            # Without the rest of a sum of floats: that would print as -0.00
            value = self.currency_id.round(value) + 0.0
            return formatLang(self.env, value, digits=self.currency_id.decimal_places)
        return format_date(self.env, value) if kind == "date" else value

    # --- For the sheets -------------------------------------------------------------------

    def _pan_rows(self, query, **values):
        self.env.cr.execute(
            SQL(
                query,
                **{
                    "companies": self.company_ids._ids,
                    "start": self.date_from,
                    "end": self.date_to,
                    "last_start": self.compare_from,
                    "last_end": self.compare_to,
                    **values,
                },
            )
        )
        return self.env.cr.dictfetchall()

    def _pan_zero(self, amount):
        return self.currency_id.is_zero(amount)

    def _pan_accounts(self, ids):
        """[(account, name)] by code. The code of an account is per company."""
        accounts = self.env["account.account"].sudo().browse(set(ids))
        named = []
        for account in accounts:
            for company in self.company_ids.sudo():
                account = account.with_company(company)
                if account.code:
                    break
            named.append((account, f"{account.code or ''} {account.name}".strip()))
        return sorted(named, key=lambda pair: (pair[1], pair[0].id))

    def _pan_difference(self, amount):
        """The last row of a comparison: it stands out when it is not zero"""
        return "total" if self._pan_zero(amount) else "alert"
