# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import api, fields, models

from . import filing


class VatStatementLine(models.Model):
    _inherit = "l10n.nl.vat.statement.line"

    pan_filing_omzet = fields.Integer(
        string="Turnover to file", compute="_compute_pan_filing"
    )
    pan_filing_btw = fields.Integer(string="VAT to file", compute="_compute_pan_filing")

    @api.depends("omzet", "btw", "code", "statement_id.line_ids.btw")
    def _compute_pan_filing(self):
        for line in self:
            line.pan_filing_omzet = (
                filing.whole_euros(line.omzet, "neutral")
                if line.code in filing.TURNOVER
                else 0
            )
            line.pan_filing_btw = line._pan_filing_btw()

    def _pan_filing_btw(self):
        """The VAT column in whole euros. 5a and 5c are sums, so they are
        added up from the rounded rubrieken, as the Belastingdienst's own
        program does ([BTW] "Totaal te betalen of terug te vragen": "Het
        aangifteprogramma berekent automatisch het bedrag")."""
        self.ensure_one()
        siblings = {ln.code: ln for ln in self.statement_id.line_ids}

        def rounded(code):
            sibling = siblings.get(code)
            if not sibling:
                return 0
            if code in filing.PAYABLE:
                return filing.whole_euros(sibling.btw, "payable")
            if code in filing.DEDUCTIBLE:
                return filing.whole_euros(sibling.btw, "deductible")
            return filing.whole_euros(sibling.btw, "neutral")

        if self.code == "5a":
            return sum(rounded(code) for code in filing.PAYABLE)
        if self.code == "5c":
            return sum(rounded(code) for code in filing.PAYABLE) - rounded("5b")
        if self.code in filing.PAYABLE + filing.DEDUCTIBLE + ("5d", "5e", "5f"):
            return rounded(self.code)
        return 0
