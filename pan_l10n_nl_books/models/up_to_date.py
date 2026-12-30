# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""Is everything of the period on the return? What was posted after Update is not in the
amounts, but OCA's Post links it to the return all the same, so no later return has it."""

from odoo import models
from odoo.exceptions import UserError
from odoo.fields import Domain

from . import filing


class VatStatement(models.Model):
    _inherit = "l10n.nl.vat.statement"

    def post(self):
        self._pan_check_updated()
        return super().post()

    def _pan_confirm(self, step):
        if step == "post":
            self._pan_check_updated()
        return super()._pan_confirm(step)

    def _pan_check_updated(self):
        for statement in self:
            if statement._pan_changed():
                raise UserError(self.env._("Entries changed. Press Update."))

    def _pan_changed(self):
        """Would Update give other amounts than the ones on this draft?"""
        self.ensure_one()
        if self.state != "draft" or not self.line_ids or self.parent_id:
            return False
        lines = self._prepare_lines()
        self._set_statement_lines(lines, self._compute_move_lines())
        self._set_statement_lines(lines, self._compute_past_invoices_move_lines())
        self._finalize_lines(lines)
        # 5a and 5c are sums of these, 5d to 5f are filled in by hand.
        now = self.line_ids.filtered(
            lambda ln: ln.code in filing.TURNOVER + filing.DEDUCTIBLE
        )
        return any(
            not self.currency_id.is_zero(line[column] - lines[line.code].get(column, 0))
            for line in now
            for column in ("omzet", "btw")
        )

    def _pan_check_complete(self):
        messages = []
        if self._pan_changed():
            messages.append(self.env._("Entries changed. Press Update."))
        drafts = self._pan_drafts()
        if drafts:
            names = drafts.partner_id.mapped("display_name")
            if not all(move.partner_id for move in drafts):
                names.append(self.env._("(no customer)"))
            messages.append(
                self.env._(
                    "Draft invoices and bills, not on this return: %(names)s.",
                    names=", ".join(names[:10]) + (", ..." if names[10:] else ""),
                )
            )
        return messages

    def _pan_drafts(self):
        """Of an open return: what is dated in the period and waits to be posted"""
        Move = self.env["account.move"]
        if self.state != "draft":
            return Move
        day = "invoice_date" if self.is_invoice_basis else "date"
        return Move.search(
            Domain("company_id", "in", self._get_company_ids_full_list())
            & Domain("state", "=", "draft")
            & Domain("move_type", "!=", "entry")
            & Domain("invoice_date", "!=", False)
            & Domain(day, ">=", self.from_date)
            & Domain(day, "<=", self.to_date)
            & Domain("amount_total", "!=", 0),
            order="invoice_date, id",
        )
