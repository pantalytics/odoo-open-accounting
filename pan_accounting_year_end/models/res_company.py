# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

import calendar
from datetime import date, timedelta

from dateutil.relativedelta import relativedelta

from odoo import fields, models

# Returns of other apps that keep a record with these fields: (words, the status that says
# it is filed). An app that is not there is passed over.
RECORDS = {
    "pan.oss.return": ("OSS", "filed"),
}


def month_after(day):
    """The last day of the next month"""
    day = day + relativedelta(months=1)
    return day.replace(day=calendar.monthrange(day.year, day.month)[1])


def intrastat_due(country, day):
    """The 20th of the next month in Belgium (National Bank), elsewhere the tenth working day,
    as the CBS asks (manual 2027, 2.5). Holidays are not known here: early, never too late."""
    day = day + relativedelta(months=1, day=1)
    if country == "BE":
        return day.replace(day=20)
    days = [day + relativedelta(days=n) for n in range(14)]
    return [day for day in days if day.weekday() < 5][9]


class ResCompany(models.Model):
    _inherit = "res.company"

    def _pan_files_returns(self):
        self.ensure_one()
        return bool(
            self._pan_dutch()
            or "pan.tax.closing" in self.env
            and self.env["pan.tax.closing"]
            .sudo()
            .search_count([("company_id", "=", self.id)], limit=1)
        )

    def _pan_dutch(self):
        return "l10n.nl.vat.statement" in self.env and (
            self.account_fiscal_country_id.code == "NL"
        )

    def _pan_returns(self, date_from, date_to):
        """The tax returns of this company of which the period ends between two days. An app
        with a return of its own adds it here. With pan_coming in the context also the
        periods that are not over yet.

        :return: [dict] with name, date_from, date_to, date_due, state (open, done), and
            the record, or the model and the context to make one with
        """
        self.ensure_one()
        rows = []
        if self._pan_dutch():
            rows += self._pan_dutch_returns(date_from, date_to)
        elif "pan.tax.closing" in self.env:
            rows += self._pan_closing_returns(date_from, date_to)
        for model, (name, filed) in RECORDS.items():
            if model in self.env:
                rows += self._pan_recorded_returns(
                    model, name, filed, date_from, date_to
                )
        if "intrastat.product.declaration" in self.env:
            rows += self._pan_intrastat_returns(date_from, date_to)
        return rows

    def _pan_intrastat_returns(self, date_from, date_to):
        """The declarations that somebody made, per month and flow the last revision. That
        a month has none says nothing: the statistics office tells who has to declare, and
        the OCA settings say yes for every company until somebody changes them."""
        names = {
            "arrivals": self.env._("Intrastat Arrivals"),
            "dispatches": self.env._("Intrastat Dispatches"),
        }
        last = {}
        for record in (
            self.env["intrastat.product.declaration"]
            .sudo()
            .search(
                [
                    ("company_id", "=", self.id),
                    ("year_month", ">=", f"{date_from:%Y-%m}"),
                    ("year_month", "<=", f"{date_to:%Y-%m}"),
                ],
                order="year_month, declaration_type, revision",
            )
        ):
            last[record.year_month, record.declaration_type] = record
        rows = []
        for record in last.values():
            start = date(int(record.year), int(record.month), 1)
            end = start + relativedelta(day=31)
            if date_from <= end <= date_to:
                rows.append(
                    {
                        "name": names[record.declaration_type],
                        "date_from": start,
                        "date_to": end,
                        "date_due": intrastat_due(
                            self.account_fiscal_country_id.code, end
                        ),
                        "state": "done" if record.state == "done" else "open",
                        "record": record,
                    }
                )
        return rows

    def _pan_recorded_returns(self, model, name, filed, date_from, date_to):
        """The records of these periods, and each period after the last one that is over:
        who files this return files the next one too."""
        Return = self.env[model].sudo()
        mine = [("company_id", "=", self.id)]
        records = Return.search(
            [*mine, ("date_to", ">=", date_from), ("date_to", "<=", date_to)],
            order="date_to",
        )
        rows = [
            {
                "name": name,
                "date_from": record.date_from,
                "date_to": record.date_to,
                "date_due": record.date_due,
                "state": "done" if record.state == filed else "open",
                "record": record,
            }
            for record in records
        ]
        last = Return.search(mine, order="date_to desc", limit=1)
        if not last:
            return rows
        months = self._pan_months(last.date_from, last.date_to)
        until = self._pan_until(date_to)
        start = last.date_to + timedelta(days=1)
        while (end := start + relativedelta(months=months, days=-1)) <= until:
            if end >= date_from:
                rows.append(
                    {
                        "name": name,
                        "date_from": start,
                        "date_to": end,
                        "date_due": month_after(end),
                        "state": "open",
                        "model": model,
                    }
                )
            start = end + timedelta(days=1)
        return rows

    def _pan_until(self, day):
        if self.env.context.get("pan_coming"):
            return day
        return min(day, fields.Date.context_today(self) - timedelta(days=1))

    def _pan_months(self, date_from, date_to):
        days = (date_to - date_from).days
        return 1 if days < 45 else 3 if days < 150 else 12

    # --- The Netherlands ---------------------------------------------------------------

    def _pan_dutch_unit(self):
        """This company and its branches without a VAT number of their own. None when it is
        such a branch itself: it files with the company above it."""
        if not hasattr(self, "_pan_btw_companies"):
            # Without Dutch Bookkeeping nobody puts the branches on the return
            own = [("company_id", "=", self.id)]
            Statement = self.env["l10n.nl.vat.statement"].sudo()
            if self.parent_id and not Statement.search_count(own, limit=1):
                return self.browse()
            return self
        if self._pan_btw_company() != self:
            return self.browse()
        return self._pan_btw_companies()

    def _pan_dutch_exempt(self, date_from, date_to):
        """A scheme can say that there is no return to file: a hook of Dutch Bookkeeping"""
        return hasattr(self, "_pan_no_vat_return") and self._pan_no_vat_return(
            date_from, date_to
        )

    def _pan_dutch_returns(self, date_from, date_to):
        """The VAT return and the ICP. Also a period without a return: a return is asked
        for every period, from the first entry with VAT on."""
        Statement = self.env["l10n.nl.vat.statement"].sudo()
        companies = self._pan_dutch_unit()
        if not companies:
            return []
        # A member of a fiscal unity is on the return of another company
        all_of_them = Statement.search(
            [
                "|",
                ("company_id", "=", self.id),
                "&",
                ("multicompany_fiscal_unit", "=", True),
                ("fiscal_unit_company_ids", "in", self.ids),
            ],
            order="to_date",
        )
        Item = self.env["account.move.line"].sudo()
        taxed = [
            ("company_id", "in", companies.ids),
            ("parent_state", "=", "posted"),
            "|",
            ("tax_ids", "!=", False),
            ("tax_line_id", "!=", False),
        ]
        first = Item.search(taxed, order="date", limit=1).date
        if not all_of_them and not first:
            return []
        periods = [
            (statement.from_date, statement.to_date, statement)
            for statement in all_of_them
            if date_from <= statement.to_date <= date_to
        ]
        months = 3
        if all_of_them:
            months = self._pan_months(
                all_of_them[-1].from_date, all_of_them[-1].to_date
            )
        start = date_from + relativedelta(
            months=-((date_from.month - 1) % months), day=1
        )
        last_day = self._pan_until(date_to)
        while (end := start + relativedelta(months=months, days=-1)) <= last_day:
            covered = any(
                statement.from_date <= end and statement.to_date >= start
                for statement in all_of_them
            )
            asked = first and end >= first and not self._pan_dutch_exempt(start, end)
            if not covered and asked:
                periods.append((start, end, Statement))
            start = end + timedelta(days=1)
        tags = (
            self.env["account.account.tag"]
            .sudo()
            .search([("country_id.code", "=", "NL"), ("applicability", "=", "taxes")])
            .filtered(lambda tag: (tag.name or "").lstrip("+-").startswith("3b"))
        )
        rows = []
        for start, end, statement in sorted(periods, key=lambda period: period[1]):
            yearly = self._pan_months(start, end) == 12
            row = {
                "date_from": start,
                "date_to": end,
                "record": statement,
                "model": statement._name,
                "context": {
                    "default_from_date": fields.Date.to_string(start),
                    "default_to_date": fields.Date.to_string(end),
                    "default_company_id": self.id,
                },
            }
            # Belastingdienst: within a month after the period, a yearly return before 1 April
            due = month_after(end)
            if yearly:
                due = end + relativedelta(months=3, day=31)
            rows.append(
                {
                    **row,
                    "name": self.env._("VAT Return"),
                    "date_due": due,
                    "state": self._pan_dutch_state(statement, due),
                }
            )
            supplies = Item.search_count(
                [
                    *taxed[:2],
                    ("tax_tag_ids", "in", tags.ids),
                    ("date", ">=", start),
                    ("date", "<=", end),
                ],
                limit=1,
            )
            if supplies:
                due = month_after(end)
                rows.append(
                    {
                        **row,
                        "name": self.env._("ICP"),
                        "date_due": due,
                        "state": self._pan_dutch_state(statement, due),
                    }
                )
        return rows

    def _pan_dutch_state(self, statement, due):
        """Posting closes the figures, the last step says that they were sent. Who never
        took that step has no list of returns of years ago."""
        year_ago = fields.Date.context_today(self) - relativedelta(years=1)
        filed = statement.state == "final" or (
            statement.state == "posted" and due < year_ago
        )
        return "done" if filed else "open"

    # --- Other countries, from the VAT closing entry --------------------------------------

    def _pan_closing_returns(self, date_from, date_to):
        return self._pan_recorded_returns(
            "pan.tax.closing", self.env._("VAT Return"), "posted", date_from, date_to
        )
