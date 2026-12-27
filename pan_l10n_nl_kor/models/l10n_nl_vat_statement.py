# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import models
from odoo.tools import float_is_zero


class VatStatement(models.Model):
    _inherit = "l10n.nl.vat.statement"

    def _get_all_statement_move_lines(self):
        """VAT that is cost belongs on no rubriek, so nothing is wrong with it"""
        items = super()._get_all_statement_move_lines()
        schemes = self.company_id._pan_kor_position().tax_ids
        return items.filtered(
            lambda ml: ml.tax_line_id not in schemes or ml.tax_tag_ids
        )

    def _pan_checks(self):
        messages = super()._pan_checks()
        root = self.company_id.sudo().root_id
        start, end = root.pan_kor_start, root.pan_kor_end
        if not self.line_ids or not start or not self.from_date or not self.to_date:
            return messages
        if start > self.to_date or (end and end < self.from_date):
            return messages
        if wrong := root._pan_kor_wrong_entries(self.from_date, self.to_date):
            messages.append(
                self.env._(
                    "Entries with VAT in the time of the small businesses scheme (KOR): "
                    "%s.",
                    self._pan_names(wrong),
                )
            )
        if start > self.from_date or (end and end < self.to_date):
            return messages  # A part of the period is outside the scheme
        amounts = [n for line in self.line_ids for n in (line.omzet, line.btw)]
        if all(float_is_zero(n or 0, precision_digits=2) for n in amounts):
            # [KOR] "U doet geen btw-aangifte meer."
            messages.append(
                self.env._("Small businesses scheme (KOR): no VAT return to file.")
            )
        else:
            # [INC] "Vraag de aangifte dan zelf schriftelijk aan bij uw belastingkantoor."
            messages.append(
                self.env._(
                    "Small businesses scheme (KOR): ask the tax office in writing for a "
                    "VAT return (incidentele btw-aangifte) and copy this one."
                )
            )
        return messages
