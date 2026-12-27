# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""What OCA's l10n_nl_tax_statement lacks to file with: the ICP declaration
built from Odoo's own 3bg/3bs/3bt tags, the return in whole euros, the ICP
deadline, and the checks to run before filing. Sources in ``filing.py``."""

from dateutil.relativedelta import relativedelta

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.fields import Domain
from odoo.tools import float_compare
from odoo.tools.misc import format_date, formatLang

from . import filing
from .account_chart_template import CUSTOMS_VAT, GOODS_AT_CUSTOMS

ICP_FIELD = {
    "goods": "amount_goods",
    "services": "amount_services",
    "abc": "amount_abc",
}


class VatStatement(models.Model):
    _inherit = "l10n.nl.vat.statement"

    company_id = fields.Many2one(default=lambda self: self._pan_default_company())
    pan_icp_line_ids = fields.One2many(
        "pan.l10n.nl.icp.line", "statement_id", string="ICP lines", readonly=True
    )
    pan_icp_total = fields.Monetary(
        string="ICP total", compute="_compute_pan_icp_total"
    )
    pan_icp_deadline = fields.Date(
        string="ICP declaration due",
        compute="_compute_pan_icp_deadline",
        help="The ICP declaration must arrive within one month after the "
        "period (Belastingdienst, Toelichting bij de opgaaf ICP 2026).",
    )
    pan_filing_total = fields.Integer(
        string="To pay (+) or reclaim (-), whole euros",
        compute="_compute_pan_filing_total",
    )
    pan_check_messages = fields.Text(
        string="Before you file", compute="_compute_pan_check_messages"
    )
    pan_ready = fields.Boolean(compute="_compute_pan_check_messages")
    pan_open_when_posted = fields.Text(readonly=True, copy=False)

    @api.model
    def _pan_default_company(self):
        """Of the selected companies the first one with a Dutch return"""
        companies = self.env.company | self.env.companies
        found = companies.filtered(lambda c: c._pan_files_btw())[:1]
        if not found:
            raise UserError(self._pan_no_dutch_return(self.env.company))
        return found

    @api.model
    def _pan_no_dutch_return(self, company):
        return self.env._("%s files no Dutch VAT return.", company.sudo().name)

    @api.constrains("company_id")
    def _check_pan_company(self):
        for company in self.company_id:
            if not company._pan_files_btw():
                raise ValidationError(self._pan_no_dutch_return(company))

    @api.model
    def default_get(self, fields_list):
        """The month, quarter or year after the last return, as long as that one. OCA
        proposes the fiscal year. Without a return yet it is the last quarter that is
        over, which is what the Belastingdienst gives most entrepreneurs."""
        values = super().default_get(fields_list)
        if "from_date" not in fields_list or "to_date" not in fields_list:
            return values
        company = self.env.company
        if own := values.get("company_id"):
            company = company.browse(own)
        if not {"default_from_date", "default_to_date"} & set(self.env.context):
            values["from_date"], values["to_date"] = self._pan_next_period(company)
        if "name" in values and not self.env.context.get("default_name"):
            values["name"] = self._statement_display_name(
                company.name,
                fields.Date.to_date(values["from_date"]),
                fields.Date.to_date(values["to_date"]),
            )
        return values

    def _pan_next_period(self, company):
        last = self.search(
            [("company_id", "=", company.id)], order="to_date desc", limit=1
        )
        if last:
            days = (last.to_date - last.from_date).days
            months = 1 if days < 45 else 3 if days < 150 else 12
            start = last.to_date + relativedelta(days=1)
        else:
            months = 3
            today = fields.Date.context_today(self)
            start = today + relativedelta(months=-((today.month - 1) % 3) - 3, day=1)
        return start, start + relativedelta(months=months, day=1, days=-1)

    @api.model_create_multi
    def create(self, vals_list):
        """OCA names a return after the fiscal year, whatever its dates are"""
        company = self.env["res.company"]
        for vals in vals_list:
            if not vals.get("name") and vals.get("from_date") and vals.get("to_date"):
                own = company.browse(vals.get("company_id")) or self.env.company
                vals["name"] = self._statement_display_name(
                    own.name,
                    fields.Date.to_date(vals["from_date"]),
                    fields.Date.to_date(vals["to_date"]),
                )
        return super().create(vals_list)

    @api.depends("pan_icp_line_ids.amount_total")
    def _compute_pan_icp_total(self):
        for statement in self:
            statement.pan_icp_total = sum(
                statement.pan_icp_line_ids.mapped("amount_total")
            )

    @api.depends("to_date")
    def _compute_pan_icp_deadline(self):
        for statement in self:
            statement.pan_icp_deadline = (
                filing.icp_deadline(statement.to_date) if statement.to_date else False
            )

    @api.depends("line_ids.pan_filing_btw")
    def _compute_pan_filing_total(self):
        for statement in self:
            line_5c = statement.line_ids.filtered(lambda ln: ln.code == "5c")
            statement.pan_filing_total = line_5c[:1].pan_filing_btw

    @api.depends(
        "line_ids.omzet",
        "line_ids.btw",
        "pan_icp_line_ids.vat",
        "pan_icp_line_ids.amount_total",
        "state",
    )
    def _compute_pan_check_messages(self):
        for statement in self:
            messages = statement._pan_checks_for_all()
            text = "\n".join(f"- {m}" for m in messages)
            if statement.state != "draft" and statement.pan_open_when_posted:
                text = statement.pan_open_when_posted
            statement.pan_check_messages = text
            statement.pan_ready = not text

    # ICP ---------------------------------------------------------------------

    def _pan_icp_values(self):
        """Group the statement's 3b journal items per customer, and per company of a
        fiscal unit: that has one return, but each company its own ICP declaration."""
        self.ensure_one()
        per_partner = {}
        for line in self._get_all_statement_move_lines().sudo():
            kinds = {filing.icp_kind(tag.name) for tag in line.tax_tag_ids} - {None}
            if not kinds:
                continue
            # One base line carries one 3b tag; take the first if odd data has two.
            kind = sorted(kinds)[0]
            partner = line.partner_id.commercial_partner_id
            amount = -line.balance
            if line.company_currency_id != self.currency_id:
                amount = line.company_currency_id._convert(
                    amount, self.currency_id, self.company_id, line.date
                )
            company = self._pan_vat_number_company(line.company_id)
            vals = per_partner.setdefault(
                (company, partner.id),
                {
                    "statement_id": self.id,
                    "company_id": company.id,
                    "partner_id": partner.id or False,
                    "country_code": partner.country_id.code or False,
                    "vat": filing.vat_number(partner),
                    "amount_goods": 0.0,
                    "amount_services": 0.0,
                    "amount_abc": 0.0,
                },
            )
            vals[ICP_FIELD[kind]] += amount
        return list(per_partner.values())

    def pan_icp_update(self):
        for statement in self:
            statement.pan_icp_line_ids.unlink()
            self.env["pan.l10n.nl.icp.line"].create(statement._pan_icp_values())

    def statement_update(self):
        res = super().statement_update()
        self.pan_icp_update()
        return res

    def _finalize_lines(self, lines):
        """The turnover of a rubriek has the sign of Odoo's own Dutch tax report: sales
        (1a to 1d) are credits, what was bought (2a, 4a, 4b) is a debit.

        OCA gave it the sign of its VAT. So a period in which the two differ, by a
        correction of the VAT or more credit notes than sales in a 0% period, reported
        the turnover with the wrong sign."""
        turnover = {
            code: lines[code]["omzet"]
            for code in ("1a", "1b", "1c", "1d", "2a", "4a", "4b")
        }
        lines = super()._finalize_lines(lines)
        for code, amount in turnover.items():
            lines[code]["omzet"] = amount if code[0] == "1" else -amount
        return lines

    def _pan_note_turnover_sign(self):
        """Posted before this module gave the turnover its own sign: say what it would be
        now. The return itself stays as it was filed."""
        for statement in self:
            items = statement.move_line_ids.filtered(
                lambda ml: ml.tax_ids or ml.tax_line_id
            )
            lines = statement._prepare_lines()
            statement._set_statement_lines(lines, items)
            statement._finalize_lines(lines)
            currency = statement.currency_id
            turned = [
                f"{line.code} {formatLang(self.env, line.omzet)} -> "
                f"{formatLang(self.env, lines[line.code]['omzet'])}"
                for line in statement.line_ids.sorted("code")
                if not currency.is_zero(line.omzet)
                and currency.is_zero(line.omzet + lines[line.code].get("omzet", 0.0))
            ]
            if turned:
                statement.message_post(
                    body=self.env._(
                        "The turnover on this return has the wrong sign: %(lines)s. "
                        "The return is not changed. Check if a correction is needed.",
                        lines=", ".join(turned),
                    )
                )

    # Posting -----------------------------------------------------------------

    def post(self):
        """What was open is kept, for the PDF and for who looks back. An entry with only
        a tax grid that was named here is on this return: the next one is silent."""
        self.ensure_one()
        self._pan_check_period_once()
        by_hand = self._pan_tagged_by_hand() | self._pan_tagged_by_hand(earlier=True)
        self.pan_open_when_posted = self.pan_check_messages
        res = super().post()
        by_hand.move_id.filtered(lambda move: not move.l10n_nl_vat_statement_id).write(
            {"l10n_nl_vat_statement_id": self.id}
        )
        return res

    def _pan_posted_for(self):
        """Returns that were posted for a day of this one, of this company or of a unit
        it is in"""
        self.ensure_one()
        return self.sudo().search(
            Domain("id", "!=", self.id)
            & Domain("state", "in", ("posted", "final"))
            & Domain("from_date", "<=", self.to_date)
            & Domain("to_date", ">=", self.from_date)
            & (
                Domain("company_id", "=", self.company_id.id)
                | (
                    Domain("multicompany_fiscal_unit", "=", True)
                    & Domain("fiscal_unit_company_ids", "in", self.company_id.ids)
                )
            )
        )

    def _pan_check_period_once(self):
        """A second return of a period would be empty, and close it twice. A correction
        is on the return itself, back to draft, or on the next one."""
        for other in self._pan_posted_for():
            if other.state == "posted":
                raise UserError(
                    self.env._(
                        "%s is posted for this period. Reset it to draft to correct it.",
                        other.name,
                    )
                )
            raise UserError(
                self.env._(
                    "%s is final for this period. Put corrections on the next return.",
                    other.name,
                )
            )

    def pan_confirm_post(self):
        self._pan_check_period_once()
        return self._pan_confirm("post")

    def pan_confirm_finalize(self):
        return self._pan_confirm("finalize")

    def _pan_confirm(self, step):
        self.ensure_one()
        if self.pan_ready:
            return getattr(self, step)()
        wizard = self.env["pan.l10n.nl.vat.confirm"].create(
            {"statement_id": self.id, "step": step}
        )
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Before you file"),
            "res_model": wizard._name,
            "res_id": wizard.id,
            "view_mode": "form",
            "target": "new",
        }

    def _get_all_statement_move_lines(self):
        """Posted, OCA takes every item of the entries. One without a tax is not counted."""
        items = super()._get_all_statement_move_lines()
        return items.filtered(lambda ml: ml.tax_ids or ml.tax_line_id)

    def reset(self):
        moves = self.env["account.move"].search(
            [("l10n_nl_vat_statement_id", "in", self.ids)]
        )
        res = super().reset()
        # OCA's reset (19.0.1.1.0) clears the link on the journal items with
        # raw SQL but leaves it on the entries, so the next Update finds
        # nothing. Clear it on the entries too (to report upstream).
        self.env.invalidate_all()
        moves.write({"l10n_nl_vat_statement_id": False})
        self.pan_open_when_posted = False
        self.pan_icp_update()
        return res

    def _modifiable_values_when_posted(self):
        return super()._modifiable_values_when_posted() + ["pan_icp_line_ids"]

    # Checks ------------------------------------------------------------------

    def _pan_checks(self):
        """What to fix before filing. Each check names its source."""
        self.ensure_one()
        messages = []
        if not self.line_ids:
            return [self.env._("Press Update to compute the return.")]
        messages += self._pan_check_complete()
        messages += self._pan_check_branches()
        line_3b = self.line_ids.filtered(lambda ln: ln.code == "3b")[:1]
        # [ICP] "Het totaalbedrag van rubriek 3 van de opgaaf ... moet gelijk
        # zijn aan het totaal van vraag 3b van de btw-aangifte(n)".
        if float_compare(line_3b.omzet, self.pan_icp_total, precision_rounding=0.01):
            messages.append(
                self.env._(
                    "The ICP lines add up to %(icp)s, rubriek 3b says %(r3b)s. "
                    "The Belastingdienst wants them equal.",
                    icp=formatLang(self.env, self.pan_icp_total),
                    r3b=formatLang(self.env, line_3b.omzet),
                )
            )
        for company in self.pan_icp_line_ids.company_id.sudo():
            if not company.vat:
                messages.append(
                    self.env._(
                        "%s has no VAT number for its ICP declaration.", company.name
                    )
                )
        europe = self.env.ref("base.europe").country_ids.mapped("code")
        for icp in self.pan_icp_line_ids:
            name = icp.partner_id.display_name or self.env._("(no customer)")
            # [BTW] 3b and [ICP]: 0% only for a customer "met een geldig btw-id
            # uit een ander EU-land dan Nederland".
            if not icp.vat:
                messages.append(
                    self.env._("%(name)s has no VAT number for the ICP.", name=name)
                )
            # [ICP] "Zakendoen met het Verenigd Koninkrijk": Northern Ireland
            # (XI) stays in for goods.
            if icp.country_code == "NL" or (
                icp.country_code not in europe and icp.country_code != "XI"
            ):
                messages.append(
                    self.env._(
                        "%(name)s is in %(country)s, which is not another EU country.",
                        name=name,
                        country=icp.country_code or self.env._("no country"),
                    )
                )
        # A VAT amount with no rubriek lands nowhere on the return. (A base
        # line may: Dutch purchases report only their VAT, at 5b.)
        # Foreign VAT of the One Stop Shop goes on the OSS return.
        oss = self.env.ref("l10n_eu_oss.tag_oss", raise_if_not_found=False)
        # Kasstelsel: the VAT of an unpaid invoice comes on a return once it is paid.
        due = self.env["account.move.line"]._get_tax_exigible_domain()
        untagged = (
            self._get_all_statement_move_lines()
            .filtered(
                lambda ml: (
                    ml.tax_line_id
                    and not ml.tax_tag_ids.filtered(
                        lambda t: t == oss or t.country_id.code == "NL"
                    )
                )
            )
            .filtered_domain(due)
        )
        if untagged:
            messages.append(
                self.env._(
                    "VAT without a Dutch rubriek, so not on this return: %(moves)s "
                    "(%(amount)s).",
                    amount=formatLang(self.env, -sum(untagged.mapped("balance"))),
                    moves=", ".join(sorted(set(untagged.move_id.mapped("name")))),
                )
            )
        messages += self._pan_check_import()
        messages += self._pan_check_by_hand()
        messages += self._pan_check_left_out()
        messages += self._pan_check_untaxed()
        # 5d to 5f are not in the 2026 Toelichting bij de btw-aangifte.
        odd = self.line_ids.filtered(
            lambda ln: ln.code in ("5d", "5e", "5f") and ln.btw
        )
        if odd:
            messages.append(
                self.env._(
                    "Rubriek %(codes)s has an amount. Ask your accountant: the "
                    "2026 return does not explain these.",
                    codes=", ".join(odd.mapped("code")),
                )
            )
        return messages

    def _pan_check_import(self):
        """0% Import is on no rubriek: the VAT is on the bill of the customs. A service
        is at 4a, and without a product nobody can tell which of the two it is."""
        ref = (
            self.env["account.chart.template"].sudo().with_company(self.company_id).ref
        )
        at_customs = ref(GOODS_AT_CUSTOMS, raise_if_not_found=False)
        customs = ref(CUSTOMS_VAT, raise_if_not_found=False)
        if not at_customs or not customs:
            return []
        items = self._get_all_statement_move_lines()
        # By tax group: the small businesses scheme has a customs tax of its own
        taxes = items.tax_line_id | items.tax_ids
        came = customs in taxes or customs.tax_group_id in taxes.tax_group_id
        unknown = items.filtered(
            lambda ml: (
                at_customs in ml.tax_ids
                and (ml.product_id.type == "service" or not ml.product_id and not came)
            )
        )
        if not unknown:
            return []
        return [
            self.env._(
                "%(tax)s is for goods, and not on this return: %(moves)s. A service "
                "is at 4a.",
                tax=at_customs.name,
                moves=self._pan_names(unknown.move_id),
            )
        ]

    def _pan_per_rubriek(self, items):
        """{(code, column): (amount, entries)} with the sign the return has"""
        tags, found = self._get_tags_map(), {}
        for item in items:
            for tag in item.tax_tag_ids.filtered(lambda tag: tag.id in tags):
                code, column = tags[tag.id]
                code = self._strip_sign_in_tag_code(code)
                column = "btw" if column == "btw" else "omzet"
                bought = code in ("2a", "4a", "4b") and column == "omzet"
                amount = item.balance if bought or code == "5b" else -item.balance
                total, moves = found.get((code, column), (0.0, item.move_id))
                found[code, column] = (total + amount, moves | item.move_id)
        return {
            key: found[key]
            for key in sorted(found)
            if not self.currency_id.is_zero(found[key][0])
        }

    def _pan_rubriek_name(self, code, column):
        if column == "btw":
            return self.env._("%s VAT", code)
        return self.env._("%s turnover", code)

    def _pan_names(self, moves):
        moves = moves.sorted(lambda move: (move.date, move.id))
        return ", ".join(moves[:10].mapped("name")) + (", ..." if moves[10:] else "")

    def _pan_check_by_hand(self):
        """The amount to add, and no advice to set a tax: that would make turnover of the
        amount, with VAT on top."""
        messages = []
        for earlier in (False, True):
            items = self._pan_tagged_by_hand(earlier)
            for (code, column), (amount, moves) in self._pan_per_rubriek(items).items():
                values = {
                    "rubriek": self._pan_rubriek_name(code, column),
                    "amount": formatLang(self.env, amount),
                    "moves": self._pan_names(moves),
                }
                text = (
                    self.env._(
                        "%(rubriek)s: %(amount)s from before this period (%(moves)s). "
                        "Add this yourself.",
                        **values,
                    )
                    if earlier
                    else self.env._(
                        "%(rubriek)s: %(amount)s (%(moves)s). Add this yourself.",
                        **values,
                    )
                )
                if code == "3b":
                    text += " " + self.env._("Also on the ICP declaration.")
                if (code, column) == ("1e", "btw"):
                    text = self.env._(
                        "%(rubriek)s: %(amount)s (%(moves)s). There is no such box, so "
                        "correct the entry.",
                        **values,
                    )
                messages.append(text)
        return messages

    def _pan_tagged_by_hand(self, earlier=False):
        """A correction by hand, such as private use at 1d: only a tax grid on the item.
        OCA reads the items with a tax, so nobody would know that this one is missing."""
        items = self.env["account.move.line"]
        if earlier:
            period = self._pan_before()
            if not period:
                return items
        else:
            period = self._pan_days(
                Domain("date", ">=", self.from_date)
                & Domain("date", "<=", self.to_date)
            )
        return items.search(
            period
            & self._pan_company_domain()
            & Domain("parent_state", "=", "posted")
            & Domain("l10n_nl_vat_statement_id", "in", [False, *self.ids])
            & Domain("tax_ids", "=", False)
            & Domain("tax_line_id", "=", False)
            & Domain("tax_tag_ids", "in", list(self._get_tags_map()))
            & Domain("balance", "!=", 0)
        )

    def _pan_days(self, dates):
        """A domain on the date, on the day that counts for this company"""
        if not self.is_invoice_basis:
            return dates
        return (
            Domain("move_id.invoice_date", "=", False) & dates
        ) | dates.map_conditions(
            lambda c: Domain("move_id.invoice_date", c.operator, c.value)
        )

    def _pan_before(self):
        """What can be on no return, from before this period. The books start with the
        first return that was posted here. What is older was reported elsewhere, unless it
        was entered after that return was posted."""
        first = self.search(
            [
                ("company_id", "=", self.company_id.id),
                ("state", "in", ("posted", "final")),
                ("from_date", "<", self.from_date),
            ],
            order="from_date",
            limit=1,
        )
        if not first or self.state != "draft":
            return None
        since = self._pan_days(
            Domain("date", ">=", first.from_date) & Domain("date", "<", self.from_date)
        )
        if first.date_posted:
            since |= self._pan_days(Domain("date", "<", first.from_date)) & Domain(
                "move_id.create_date", ">", first.date_posted
            )
        return since

    def _pan_check_left_out(self):
        """Entries with VAT from before this period that are on no return, whatever their
        age: OCA's tab shows the last three months."""
        since = self._pan_before()
        if not since:
            return []
        items = self.env["account.move.line"].search(
            self._init_move_line_domain()
            & since
            & Domain(self.env["account.move.line"]._get_tax_exigible_domain())
        )
        # Sales with only VAT of the One Stop Shop go on the OSS return.
        if oss := self.env.ref("l10n_eu_oss.tag_oss", raise_if_not_found=False):
            items = items.filtered(lambda ml: oss not in ml.tax_tag_ids)
        # Ticked on the tab, so this return has them.
        added = self.unreported_move_ids.filtered("l10n_nl_vat_statement_include")
        items = items.filtered(lambda ml: ml.move_id not in added)
        moves = items.move_id
        if not moves:
            return []
        amounts = ", ".join(
            f"{self._pan_rubriek_name(*key)} {formatLang(self.env, amount)}"
            for key, (amount, _moves) in self._pan_per_rubriek(items).items()
        )
        return [
            self.env._(
                "%(count)s entries with VAT from before this period are on no return: "
                "%(names)s (%(amounts)s). Set From Date under Include Undeclared "
                "Invoices to %(day)s, and add them.",
                count=len(moves),
                names=self._pan_names(moves),
                amounts=amounts or "-",
                day=format_date(self.env, min(m.invoice_date or m.date for m in moves)),
            )
        ]
