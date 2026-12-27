# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""What to look at before a return is filed. A problem stops it, a warning does not."""

from odoo import api, models
from odoo.tools import SQL, format_date, formatLang

from odoo.addons.l10n_eu_oss.models.eu_tax_map import EU_TAX_MAP

from .. import rules


class PanOssReturn(models.Model):
    _inherit = "pan.oss.return"

    @api.model
    def _pan_names(self, moves):
        moves = moves.sudo().sorted(lambda move: (move.date, move.id))
        return ", ".join(moves[:10].mapped("name")) + (", ..." if moves[10:] else "")

    def _pan_money(self, amount):
        return formatLang(self.env, amount, currency_obj=self.euro_id)

    # --- Problems ----------------------------------------------------------------------

    def _pan_problems(self, values):
        _ = self.env._
        Country, Move = self.env["res.country"], self.env["account.move"]
        found = []
        if not self.company_id.vat:
            found.append(_("%s has no VAT number.", self.company_id.name))
        if not values["taxes"]:
            found.append(
                _(
                    "There are no OSS taxes. Switch on EU Intra-community Distance "
                    "Selling in the Settings."
                )
            )
        if lost := self._pan_without_country(values["taxes"]):
            found.append(
                _(
                    "Fill in the OSS Country on these taxes: %s.",
                    ", ".join(lost.mapped("name")),
                )
            )
        for currency, day in sorted(values["need"]):
            found.append(
                _(
                    "Get the exchange rate of %(currency)s on %(day)s.",
                    currency=self.env["res.currency"].browse(currency).name,
                    day=format_date(self.env, day),
                )
            )
        # [GUIDE] "The part of the VAT return referring to supplies carried out in the
        # return period concerned cannot be negative"
        for line in values["lines"]:
            if line["part"] == "supply" and (line["vat"] < 0 or line["base"] < 0):
                moves = Move.browse(line["move_ids"]).filtered(
                    lambda m: m.move_type == "out_refund"
                )
                found.append(
                    _(
                        "%(country)s, %(rate)s%%: less than zero. Fill in the OSS Supply "
                        "Date on the credit notes of an earlier quarter: %(moves)s.",
                        country=Country.browse(line["country_id"]).name,
                        rate=f"{line['rate']:g}",
                        moves=self._pan_names(moves) or "-",
                    )
                )
        return found

    def _pan_without_country(self, taxes):
        taxes = taxes.filtered(lambda tax: not tax.pan_oss_country_id)
        if not taxes:
            return taxes
        used = self._pan_query(
            self._pan_docs(taxes),
            SQL(
                """
                SELECT DISTINCT r.account_tax_id FROM dated d
                  JOIN account_move_line l ON l.move_id = d.id
                  JOIN account_move_line_account_tax_rel r ON r.account_move_line_id = l.id
                 WHERE r.account_tax_id IN %s AND d.doc_day BETWEEN %s AND %s
                """,
                tuple(taxes.ids),
                self.date_from,
                self.date_to,
            ),
        )
        return taxes.browse([row[0] for row in used])

    # --- Warnings ----------------------------------------------------------------------

    def _pan_warnings(self, values):
        return [
            *self._pan_warn_missing_returns(),
            *self._pan_warn_too_late(values["late"]),
            *self._pan_warn_rates(values["taxes"]),
            *self._pan_warn_vat_numbers(values),
            *self._pan_warn_origin(),
            *self._pan_warn_drafts(values["taxes"]),
            *self._pan_warn_threshold(),
        ]

    def _pan_warn_missing_returns(self):
        """[GUIDE] "If a taxable person makes no One Stop Shop supplies whatsoever ... he
        is required to submit a 'nil return'"."""
        known = self.search([("company_id", "=", self.company_id.id)]).mapped(
            "date_from"
        )
        missing, day = [], min(known)
        while day < self.date_from:
            if day not in known:
                missing.append(rules.quarter_name(day))
            day = rules.quarter_start(rules.due_date(day))
        if not missing:
            return []
        return [
            self.env._(
                "There is no return for %s. One without sales is filed too.",
                ", ".join(missing),
            )
        ]

    def _pan_warn_too_late(self, late):
        """[GUIDE] "after the expiry of this three-year-period ... the taxable person will
        be required to contact the Member State of consumption directly" """
        return [
            self.env._(
                "%(quarter)s is more than three years ago, so not on this return. Contact "
                "the tax office of %(country)s about %(moves)s.",
                quarter=rules.quarter_name(quarter),
                country=self.env["res.country"].browse(country).name,
                moves=self._pan_names(self.env["account.move"].browse(moves)),
            )
            for quarter, country, moves in late
        ]

    def _pan_warn_rates(self, taxes):
        """Odoo makes the taxes from a map without dates, and a tax stays as it was made
        when a country changes its rate"""
        taxes = taxes.filtered("pan_oss_country_id")
        if not taxes:
            return []
        newest = {}
        for (_home, _rate, country), rate in EU_TAX_MAP.items():
            newest[country] = max(rate, newest.get(country, 0))

        def known(tax, day):
            code = tax.pan_oss_country_id.code
            return rules.is_known_rate(code, tax.amount, day, newest.get(code))

        used = {}
        for tax_id, move, day in self._pan_query(
            self._pan_docs(taxes),
            SQL(
                """
                SELECT DISTINCT r.account_tax_id, d.id, d.supply_day FROM dated d
                  JOIN account_move_line l ON l.move_id = d.id
                  JOIN account_move_line_account_tax_rel r ON r.account_move_line_id = l.id
                 WHERE r.account_tax_id IN %s AND d.doc_day BETWEEN %s AND %s
                """,
                tuple(taxes.ids),
                self.date_from,
                self.date_to,
            ),
        ):
            tax = taxes.browse(tax_id)
            if not known(tax, day):
                used.setdefault(tax, []).append(move)
        found = []
        for tax in taxes.filtered(lambda t: t in used):
            standard, others = rules.rates_on(tax.pan_oss_country_id.code, self.date_to)
            found.append(
                self.env._(
                    "%(tax)s: %(country)s has %(rates)s. Check %(moves)s.",
                    tax=tax.name,
                    country=tax.pan_oss_country_id.name,
                    rates=", ".join(
                        f"{rate:g}%"
                        for rate in (standard, *sorted(others, reverse=True))
                    ),
                    moves=self._pan_names(self.env["account.move"].browse(used[tax])),
                )
            )
        old = taxes.filtered(
            lambda t: t.active and t not in used and not known(t, self.date_to)
        )
        if old:
            found.append(
                self.env._(
                    "These taxes have a rate that the country does not have: %s.",
                    ", ".join(old.mapped("name")),
                )
            )
        return found

    def _pan_warn_vat_numbers(self, values):
        """[GUIDE] the scheme is for sales "to non-taxable persons". "/" is Odoo's way to say
        that there is no number."""
        moves = self.env["account.move"].sudo()
        for line in values["lines"]:
            moves |= moves.browse(line["move_ids"])
        moves = moves.filtered(
            lambda m: (m.commercial_partner_id.vat or "/").strip() not in ("", "/")
        )
        if not moves:
            return []
        return [
            self.env._(
                "OSS VAT for a customer with a VAT number: %s.", self._pan_names(moves)
            )
        ]

    def _pan_warn_origin(self):
        """[GUIDE] a sale within one country is on the VAT return there, "because these are
        not intra-Community distance sales of goods"; goods from outside the EU are in the
        import scheme"""
        europe = self.env.ref("base.europe").country_ids
        found = []
        for line in self.line_ids.filtered("dispatch_country_id"):
            origin = line.dispatch_country_id
            if origin == line.country_id or origin not in europe:
                found.append(
                    self.env._(
                        "Goods from %(origin)s to %(country)s do not belong on this "
                        "return: %(moves)s.",
                        origin=origin.name,
                        country=line.country_id.name,
                        moves=self._pan_names(line.move_ids),
                    )
                )
        return found

    def _pan_warn_drafts(self, taxes):
        drafts = (
            self.env["account.move"]
            .sudo()
            .search(
                [
                    ("company_id", "in", self._pan_companies().ids),
                    ("state", "=", "draft"),
                    ("invoice_date", ">=", self.date_from),
                    ("invoice_date", "<=", self.date_to),
                    ("line_ids.tax_ids", "in", taxes.ids),
                ]
            )
        )
        if not drafts:
            return []
        names = drafts.partner_id.mapped("display_name")
        return [
            self.env._(
                "Draft invoices, not on this return: %s.",
                ", ".join(names[:10]) + (", ..." if names[10:] else ""),
            )
        ]

    # --- The threshold -----------------------------------------------------------------

    def _pan_distance_sales(self):
        """[(day, move, amount in euros without VAT, whether it has OSS VAT)] of this year
        and the one before, up to the end of the quarter.

        [NOTES] 3.2.7: "the total value of cross-border TBE services and intra-Community
        distance sales of goods ... in the current and in the preceding calendar year",
        "exclusive of VAT". 3.2.7a: goods "from a stock of goods in another Member State"
        are not in it."""
        home, companies = self.home_country_id, self._pan_companies()
        europe = self.env.ref("base.europe").country_ids - home
        taxes = self.env["account.tax"]._pan_oss_taxes(companies)
        rows = self._pan_query(
            SQL(
                """
                SELECT l.id, m.id, COALESCE(m.invoice_date, m.date), -l.balance,
                       EXISTS (SELECT 1 FROM account_move_line_account_tax_rel r
                                WHERE r.account_move_line_id = l.id
                                  AND r.account_tax_id IN %(taxes)s)
                  FROM account_move_line l
                  JOIN account_move m ON m.id = l.move_id
                  JOIN res_partner c ON c.id = m.commercial_partner_id
                  LEFT JOIN res_partner s ON s.id = m.partner_shipping_id
                  LEFT JOIN product_product p ON p.id = l.product_id
                  LEFT JOIN product_template t ON t.id = p.product_tmpl_id
                 WHERE m.state = 'posted'
                   AND m.move_type IN ('out_invoice', 'out_refund', 'out_receipt')
                   AND m.company_id IN %(companies)s
                   AND l.display_type = 'product'
                   AND COALESCE(m.invoice_date, m.date) BETWEEN %(start)s AND %(end)s
                   AND TRIM(COALESCE(c.vat, '')) IN ('', '/')
                   AND CASE WHEN t.type = 'service'
                            THEN t.pan_digital_service AND c.country_id IN %(europe)s
                            ELSE COALESCE(s.country_id, c.country_id) IN %(europe)s END
                 ORDER BY 3, 2, 1
                """,
                taxes=tuple(taxes.ids) or (0,),
                companies=tuple(companies.ids),
                europe=tuple(europe.ids),
                start=self.date_from.replace(year=self.year - 1, month=1),
                end=self.date_to,
            )
        )
        lines = self.env["account.move.line"].sudo().browse([row[0] for row in rows])
        abroad = lines._pan_oss_origins(home)
        rate = rules.THRESHOLD_RATES.get(self.company_id.currency_id.name, 1.0)
        return [
            (day, move, float(amount) / rate, oss)
            for line, move, day, amount, oss in rows
            if line not in abroad
        ]

    def _pan_threshold(self):
        sales = self._pan_distance_sales()
        return {
            name: sum(row[2] for row in sales if row[0].year == year)
            for name, year in (
                ("threshold_year", self.year),
                ("threshold_last_year", self.year - 1),
            )
        }

    def _pan_warn_threshold(self):
        """Every sale of this quarter without OSS VAT, from the one on that went over"""
        over = self.threshold_last_year > rules.THRESHOLD
        total, late = 0.0, {}
        for day, move, amount, oss in self._pan_distance_sales():
            if day.year != self.year:
                continue
            total += amount
            over = over or total > rules.THRESHOLD
            if over and not oss and day >= self.date_from:
                late[move] = late.get(move, 0.0) + amount
        if not late:
            return []
        return [
            self.env._(
                "Sales to consumers in other EU countries are %(year)s this year and "
                "%(last)s last year, above %(limit)s. These have no OSS VAT: %(moves)s "
                "(%(amount)s).",
                year=self._pan_money(self.threshold_year),
                last=self._pan_money(self.threshold_last_year),
                limit=self._pan_money(rules.THRESHOLD),
                moves=self._pan_names(self.env["account.move"].browse(late)),
                amount=self._pan_money(sum(late.values())),
            )
        ]
