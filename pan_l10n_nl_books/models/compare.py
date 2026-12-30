# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""Compare with Odoo: our VAT return next to the one Odoo's own Dutch tax
report gives for the same company and period, rubriek by rubriek, so the
module can run in shadow before anybody files with it (docs/shadow-run.md).

Reading only: the comparison writes its own lines and nothing else."""

from odoo import api, fields, models
from odoo.exceptions import UserError

from . import odoo_tax_report

# (rubriek, column on our return, Odoo's line code, Odoo's expression label)
ROWS = [
    ("1a", "omzet", "NL_VAT_1a", "base"),
    ("1a", "btw", "NL_VAT_1a", "tax"),
    ("1b", "omzet", "NL_VAT_1b", "base"),
    ("1b", "btw", "NL_VAT_1b", "tax"),
    ("1c", "omzet", "NL_VAT_1c", "base"),
    ("1c", "btw", "NL_VAT_1c", "tax"),
    ("1d", "omzet", "NL_VAT_1d", "base"),
    ("1d", "btw", "NL_VAT_1d", "tax"),
    ("1e", "omzet", "NL_VAT_1e", "base"),
    ("2a", "omzet", "NL_VAT_2a", "base"),
    ("2a", "btw", "NL_VAT_2a", "tax"),
    ("3a", "omzet", "NL_VAT_3a", "base"),
    ("3b", "omzet", "NL_VAT_3b", "base"),
    ("3c", "omzet", "NL_VAT_3c", "base"),
    ("4a", "omzet", "NL_VAT_4a", "base"),
    ("4a", "btw", "NL_VAT_4a", "tax"),
    ("4b", "omzet", "NL_VAT_4b", "base"),
    ("4b", "btw", "NL_VAT_4b", "tax"),
    ("5a", "btw", "NL_VAT_5a", "tax"),
    ("5b", "btw", "NL_VAT_5b", "tax"),
    ("5c", "btw", "NL_VAT_5c", "tax"),
    ("5d", "btw", "NL_VAT_5d", "tax"),
    ("5e", "btw", "NL_VAT_5e", "tax"),
    ("5f", "btw", "NL_VAT_5f", "tax"),
    ("5g", "btw", "NL_VAT_5g", "tax"),
]

# Known differences, shown on the row whether or not the amounts differ.
NOTES = {
    "5d": "Ours counts 5d to 5f with the opposite sign of Odoo's. Open fiscal question 2 in the README.",
    "5e": "Ours counts 5d to 5f with the opposite sign of Odoo's. Our 5g leaves 5e out.",
    "5f": "Ours counts 5d to 5f with the opposite sign of Odoo's. Our 5g leaves 5f out.",
    "5g": "Ours is 5c + 5d (OCA). Odoo's is 5c - 5d - 5e - 5f. Open fiscal question 2 in the README.",
}


class PanL10nNlCompareLine(models.Model):
    """One amount of the VAT return, ours next to Odoo's."""

    _name = "pan.l10n.nl.compare.line"
    _description = "VAT return compared with Odoo"
    _order = "sequence, id"

    statement_id = fields.Many2one(
        "l10n.nl.vat.statement", required=True, ondelete="cascade", index=True
    )
    sequence = fields.Integer(readonly=True)
    code = fields.Char(string="Rubriek", readonly=True)
    column = fields.Selection([("omzet", "Turnover"), ("btw", "VAT")], readonly=True)
    currency_id = fields.Many2one(related="statement_id.currency_id")
    amount_ours = fields.Monetary(string="Ours", readonly=True)
    amount_odoo = fields.Monetary(string="Odoo", readonly=True)
    difference = fields.Monetary(compute="_compute_difference")
    differs = fields.Boolean(compute="_compute_difference")
    note = fields.Char(readonly=True)

    @api.depends("amount_ours", "amount_odoo")
    def _compute_difference(self):
        for line in self:
            line.difference = line.amount_ours - line.amount_odoo
            line.differs = not line.currency_id.is_zero(line.difference)


class VatStatement(models.Model):
    _inherit = "l10n.nl.vat.statement"

    pan_compare_line_ids = fields.One2many(
        "pan.l10n.nl.compare.line",
        "statement_id",
        string="Compared with Odoo",
        readonly=True,
    )
    pan_compare_source = fields.Selection(
        [
            (
                odoo_tax_report.COMMUNITY,
                "Odoo's Dutch tax report, evaluated by this module (Community)",
            ),
            (
                odoo_tax_report.ENTERPRISE,
                "Odoo's Dutch tax report, computed by Odoo Enterprise",
            ),
        ],
        string="Odoo's amounts from",
        readonly=True,
    )
    pan_compare_date = fields.Datetime(string="Compared on", readonly=True)
    pan_compare_verdict = fields.Char(
        string="Verdict", compute="_compute_pan_compare_verdict"
    )
    pan_compare_equal = fields.Boolean(compute="_compute_pan_compare_verdict")

    @api.depends("pan_compare_line_ids.differs")
    def _compute_pan_compare_verdict(self):
        for statement in self:
            lines = statement.pan_compare_line_ids
            differ = sorted(set(lines.filtered("differs").mapped("code")))
            statement.pan_compare_equal = bool(lines) and not differ
            if not lines:
                statement.pan_compare_verdict = self.env._("Press Compare with Odoo.")
            elif not differ:
                statement.pan_compare_verdict = self.env._("All rubrieken equal.")
            else:
                statement.pan_compare_verdict = self.env._(
                    "%(count)s rubrieken differ: %(codes)s.",
                    count=len(differ),
                    codes=", ".join(differ),
                )

    def _pan_compare_values(self):
        """Our amounts and Odoo's, one dict per row."""
        self.ensure_one()
        if not self.line_ids:
            raise UserError(
                self.env._("Press Update first: there is no return to compare yet.")
            )
        odoo, source = odoo_tax_report.odoo_amounts(
            self.env,
            self._get_company_ids_full_list(),
            self.from_date,
            self.to_date,
        )
        ours = {ln.code: ln for ln in self.line_ids}
        rows = []
        for sequence, (code, column, odoo_code, label) in enumerate(ROWS):
            if code == "5g":
                amount_ours = self.btw_total
            else:
                amount_ours = ours[code][column] if code in ours else 0.0
            rows.append(
                {
                    "statement_id": self.id,
                    "sequence": sequence,
                    "code": code,
                    "column": column,
                    "amount_ours": amount_ours,
                    "amount_odoo": odoo[(odoo_code, label)],
                    "note": NOTES.get(code, False),
                }
            )
        return rows, source

    def pan_compare_update(self):
        for statement in self:
            rows, source = statement._pan_compare_values()
            statement.pan_compare_line_ids.unlink()
            self.env["pan.l10n.nl.compare.line"].create(rows)
            statement.write(
                {
                    "pan_compare_source": source,
                    "pan_compare_date": fields.Datetime.now(),
                }
            )

    def _modifiable_values_when_posted(self):
        return super()._modifiable_values_when_posted() + [
            "pan_compare_source",
            "pan_compare_date",
        ]
