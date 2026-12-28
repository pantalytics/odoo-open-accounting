# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from datetime import timedelta

from dateutil.relativedelta import relativedelta

from odoo import _, api, fields, models
from odoo.exceptions import ValidationError
from odoo.fields import Domain
from odoo.tools import SQL, format_date, formatLang

from .. import kor


class ResCompany(models.Model):
    _inherit = "res.company"

    pan_kor_start = fields.Date(
        string="KOR First Day",
        help="The first day of the small businesses scheme (kleineondernemersregeling).",
    )
    pan_kor_end = fields.Date(
        string="KOR Last Day",
        help="The last day without VAT. The sale that goes over 20,000 euros has VAT "
        "itself, so the last day is the day before it.",
    )

    @api.constrains("pan_kor_start", "pan_kor_end")
    def _check_pan_kor(self):
        for company in self:
            start, end = company.pan_kor_start, company.pan_kor_end
            if end and (not start or end < start):
                raise ValidationError(
                    _("The last day of the KOR is not before its first day.")
                )

    def _pan_kor_on(self, day):
        """[KOR] "per ondernemer", so the settings are those of the main company"""
        root = self.sudo().root_id
        start, end = root.pan_kor_start, root.pan_kor_end
        return bool(start) and start <= day and (not end or day <= end)

    def _pan_kor_ref(self, xmlid):
        root = self.sudo().root_id
        if root.chart_template != "nl":
            return None
        chart = self.env["account.chart.template"].sudo().with_company(root)
        return chart.ref(xmlid, raise_if_not_found=False) or None

    def _pan_kor_position(self):
        return self._pan_kor_ref(kor.POSITION) or self.env["account.fiscal.position"]

    def _pan_kor_map(self, taxes, day):
        """The taxes of the scheme for those of a line, when it applies on that day"""
        if not taxes or not self._pan_kor_on(day):
            return taxes
        return self._pan_kor_position().map_tax(taxes).with_env(self.env)

    def _pan_kor_mark_turnover(self):
        for company in self:
            for xmlid in kor.TURNOVER:
                if tax := company._pan_kor_ref(xmlid):
                    tax.pan_kor_turnover = True

    def _pan_no_vat_return(self, date_from, date_to):
        """[KOR] "U doet geen btw-aangifte meer." Wholly within the scheme, and nothing for
        a return: VAT that was reverse-charged or charged by mistake is still filed."""
        root = self.sudo().root_id
        start, end = root.pan_kor_start, root.pan_kor_end
        if not start or date_from < start or (end and end < date_to):
            return super()._pan_no_vat_return(date_from, date_to)
        Statement = self.env["l10n.nl.vat.statement"].sudo()
        tags = Statement._get_tags_map()
        first, last = Domain("date", ">=", date_from), Domain("date", "<=", date_to)
        period = first & last
        if self.sudo().l10n_nl_tax_invoice_basis:
            invoiced = Domain("move_id.invoice_date", ">=", date_from) & Domain(
                "move_id.invoice_date", "<=", date_to
            )
            period = (Domain("move_id.invoice_date", "=", False) & period) | invoiced
        amounts = {}
        for tag, balance in (
            self.env["account.move.line"]
            .sudo()
            ._read_group(
                period
                & Domain("company_id", "in", self._pan_btw_companies().ids)
                & Domain("parent_state", "=", "posted")
                & Domain("l10n_nl_vat_statement_id", "=", False)
                & Domain("tax_tag_ids", "in", list(tags)),
                ["tax_tag_ids"],
                ["balance:sum"],
            )
        ):
            if tag.id in tags:
                code, column = tags[tag.id]
                box = (Statement._strip_sign_in_tag_code(code), column)
                amounts[box] = amounts.get(box, 0) + balance
        return all(root.currency_id.is_zero(amount) for amount in amounts.values())

    # --- The turnover ------------------------------------------------------------------

    def _pan_kor_turnover(self, start, end, but=()):
        """[OMZET] of all branches together, without VAT and without what was used in the
        business itself and is sold: that is on an account of the assets or Other Income"""
        self.env.flush_all()
        self.env.cr.execute(
            SQL(
                """
                SELECT COALESCE(-SUM(l.balance), 0)
                  FROM account_move_line l
                  JOIN account_move m ON m.id = l.move_id
                  JOIN account_account a ON a.id = l.account_id
                 WHERE m.state = 'posted' AND l.company_id IN %(companies)s
                   AND NOT m.id = ANY(%(but)s)
                   AND COALESCE(m.invoice_date, m.date) BETWEEN %(start)s AND %(end)s
                   AND a.account_type NOT IN ('asset_fixed', 'income_other')
                   AND EXISTS (
                       SELECT 1 FROM account_move_line_account_tax_rel r
                         JOIN account_tax t ON t.id = r.account_tax_id
                        WHERE r.account_move_line_id = l.id AND t.pan_kor_turnover)
                """,
                companies=tuple(self._pan_kor_companies().ids),
                start=start,
                end=end,
                but=list(but),
            )
        )
        return float(self.env.cr.fetchone()[0])

    def _pan_kor_untaxed(self, start, end):
        """Posted turnover without any tax, so not counted: what the VAT return names"""
        companies = self._pan_kor_companies()
        day = Domain("move_id.invoice_date", ">=", start) & Domain(
            "move_id.invoice_date", "<=", end
        )
        day |= (
            Domain("move_id.invoice_date", "=", False)
            & Domain("date", ">=", start)
            & Domain("date", "<=", end)
        )
        return (
            self.env["account.move.line"]
            .sudo()
            .search(
                day
                & Domain("company_id", "in", companies.ids)
                & Domain("parent_state", "=", "posted")
                & Domain("display_type", "=", "product")
                & Domain("tax_ids", "=", False)
                & Domain("tax_line_id", "=", False)
                & Domain("tax_tag_ids", "=", False)
                & Domain("balance", "!=", 0)
                & Domain("account_id.account_type", "=", "income")
                & self.env["l10n.nl.vat.statement"].sudo()._pan_sales_domain(companies)
            )
        )

    def _pan_kor_companies(self):
        return (
            self.sudo()
            .with_context(active_test=False)
            .search([("id", "child_of", self.root_id.ids)])
        )

    def _pan_kor_year(self, day):
        """The turnover of the calendar year of a day. What comes after the scheme does not
        make it end."""
        root = self.sudo().root_id
        first, last = day.replace(month=1, day=1), day.replace(month=12, day=31)
        if root.pan_kor_end and root.pan_kor_end.year == day.year:
            last = root.pan_kor_end
        return first, last

    def _pan_kor_messages(self, day=None):
        """What to do, for the settings and the overview"""
        self.ensure_one()
        root, day = self.sudo().root_id, day or fields.Date.context_today(self)
        start, end = root.pan_kor_start, root.pan_kor_end
        if not start:
            return []
        messages = []

        def money(amount):
            return formatLang(self.env, amount, currency_obj=root.currency_id)

        first, last = root._pan_kor_year(day)
        turnover = root._pan_kor_turnover(first, last)
        over = turnover > kor.LIMIT
        if end and end < day:
            # [AF] and [HERZ]
            messages += [
                _(
                    "The scheme ended on %(end)s. From %(next)s there is VAT on sales, it "
                    "is deducted on purchases, and there is a VAT return again.",
                    end=format_date(self.env, end),
                    next=format_date(self.env, end + timedelta(days=1)),
                ),
                _(
                    "The scheme can start again on %s at the earliest.",
                    format_date(self.env, kor.back_on(end)),
                ),
                _(
                    "Check if VAT on goods that are still in use can be deducted now "
                    "(herziening)."
                ),
            ]
        elif over:
            messages.append(
                _(
                    "The turnover of %(year)s is %(amount)s, above %(limit)s. Leave the "
                    "scheme at once: the sale that went over has VAT itself. Fill in the "
                    "day before that sale as KOR Last Day, and sign off in Mijn "
                    "Belastingdienst Zakelijk.",
                    year=str(day.year),
                    amount=money(turnover),
                    limit=money(kor.LIMIT),
                )
            )
        elif turnover >= kor.LIMIT * kor.WARN_FROM:
            messages.append(
                _(
                    "The turnover of %(year)s is %(amount)s. At %(limit)s the scheme "
                    "ends: %(left)s left.",
                    year=str(day.year),
                    amount=money(turnover),
                    limit=money(kor.LIMIT),
                    left=money(kor.LIMIT - turnover),
                )
            )
        untaxed = root._pan_kor_untaxed(first, last)
        if not root.currency_id.is_zero(sum(untaxed.mapped("balance"))):
            moves = untaxed.move_id.sorted("date")
            messages.append(
                _(
                    "Sales without a tax, not in the turnover: %(moves)s (%(amount)s).",
                    moves=", ".join(moves[:10].mapped("name"))
                    + (", ..." if moves[10:] else ""),
                    amount=money(-sum(untaxed.mapped("balance"))),
                )
            )
        if start > day:
            messages.append(
                _(
                    "The scheme starts on %s. Sign up in Mijn Belastingdienst Zakelijk at "
                    "least four weeks before.",
                    format_date(self.env, start),
                )
            )
        before = first - relativedelta(years=1)
        last_year = root._pan_kor_turnover(before, first - timedelta(days=1))
        if start.year == day.year and last_year > kor.LIMIT:
            messages.append(
                _(
                    "The turnover of %(year)s was %(amount)s. Above %(limit)s the scheme "
                    "cannot start this year.",
                    year=str(before.year),
                    amount=money(last_year),
                    limit=money(kor.LIMIT),
                )
            )
        if root.pan_article_23 and (not end or end >= day):
            messages.append(
                _(
                    "Article 23 Permit is on. The tax office withdraws it for "
                    "the scheme, so VAT on imports is paid at customs."
                )
            )
        if moves := root._pan_kor_wrong_entries():
            messages.append(
                _(
                    "Entries with VAT in the time of the scheme: %s.",
                    ", ".join(moves[:10].mapped("name"))
                    + (", ..." if moves[10:] else ""),
                )
            )
        return messages

    def _pan_kor_wrong_entries(self, start=None, end=None):
        """Posted with VAT that was charged or deducted. Such an entry was there before the
        scheme was filled in, or comes from the Point of Sale. A credit note has the VAT of
        its invoice."""
        root = self.sudo().root_id
        taxes = (
            self.env["account.tax"]
            .sudo()
            .with_context(active_test=False)
            .search([("company_id", "=", root.id), ("country_id.code", "=", "NL")])
            .filtered(lambda tax: tax._pan_kor_is_vat())
        )
        first = max(filter(None, (root.pan_kor_start, start)))
        last = min(
            filter(None, (root.pan_kor_end, end, fields.Date.end_of(first, "year")))
        )
        if not end and not root.pan_kor_end:
            last = max(last, fields.Date.context_today(self))
        return (
            self.env["account.move.line"]
            .sudo()
            .search(
                [
                    ("company_id", "child_of", root.id),
                    ("parent_state", "=", "posted"),
                    ("tax_line_id", "in", taxes.ids),
                    ("move_id.reversed_entry_id", "=", False),
                    "|",
                    "&",
                    ("move_id.invoice_date", ">=", first),
                    ("move_id.invoice_date", "<=", last),
                    "&",
                    "&",
                    ("move_id.invoice_date", "=", False),
                    ("date", ">=", first),
                    ("date", "<=", last),
                ]
            )
            .move_id.sorted("date")
        )

    def _pan_kor_tell(self, day):
        """One to-do at 80% and one above the limit, for each year"""
        root = self.sudo().root_id
        turnover = root._pan_kor_turnover(*root._pan_kor_year(day))
        if turnover < kor.LIMIT * kor.WARN_FROM:
            return
        journal = self.env["account.journal"].search(
            [("company_id", "=", root.id), ("type", "=", "sale")], limit=1
        )
        user = root._pan_accountant()
        if not journal or not user:
            return
        root = root.with_context(lang=user.lang)
        year = str(day.year)
        summary = (
            root.env._("KOR: turnover of %s above the limit", year)
            if turnover > kor.LIMIT
            else root.env._("KOR: turnover of %s near the limit", year)
        )
        # Also one that is done: it was told once
        known = self.env["mail.activity"].sudo().with_context(active_test=False)
        if known.search_count(
            [
                ("res_model", "=", "account.journal"),
                ("res_id", "=", journal.id),
                ("summary", "=", summary),
            ],
            limit=1,
        ):
            return
        messages = root._pan_kor_messages(day)
        journal.sudo().activity_schedule(
            "mail.mail_activity_data_todo",
            summary=summary,
            note=messages[0] if messages else "",
            user_id=user.id,
        )


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    pan_kor_start = fields.Date(related="company_id.pan_kor_start", readonly=False)
    pan_kor_end = fields.Date(related="company_id.pan_kor_end", readonly=False)
