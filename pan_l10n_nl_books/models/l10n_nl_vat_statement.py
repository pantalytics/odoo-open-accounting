# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""What OCA's l10n_nl_tax_statement lacks to file with: the ICP declaration
built from Odoo's own 3bg/3bs/3bt tags, the return in whole euros, the ICP
deadline, and the checks to run before filing. Sources in ``filing.py``."""

from odoo import api, fields, models
from odoo.tools import float_compare
from odoo.tools.misc import formatLang

from . import filing

ICP_FIELD = {
    "goods": "amount_goods",
    "services": "amount_services",
    "abc": "amount_abc",
}


class VatStatement(models.Model):
    _inherit = "l10n.nl.vat.statement"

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
    )
    def _compute_pan_check_messages(self):
        for statement in self:
            messages = statement._pan_checks()
            statement.pan_check_messages = "\n".join(f"- {m}" for m in messages)
            statement.pan_ready = not messages

    # ICP ---------------------------------------------------------------------

    def _pan_icp_values(self):
        """Group the statement's 3b journal items per customer."""
        self.ensure_one()
        per_partner = {}
        move_lines = self._get_all_statement_move_lines().sudo()
        for line in move_lines.filtered(lambda ml: ml.company_id == self.company_id):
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
            vals = per_partner.setdefault(
                partner.id,
                {
                    "statement_id": self.id,
                    "partner_id": partner.id or False,
                    "country_code": partner.country_id.code or False,
                    "vat": partner.vat or False,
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
        untagged = self._get_all_statement_move_lines().filtered(
            lambda ml: (
                ml.tax_line_id
                and not ml.tax_tag_ids.filtered(lambda t: t.country_id.code == "NL")
            )
        )
        if untagged:
            messages.append(
                self.env._(
                    "VAT without a Dutch rubriek, so not on this return: %(moves)s.",
                    moves=", ".join(sorted(set(untagged.move_id.mapped("name")))),
                )
            )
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
