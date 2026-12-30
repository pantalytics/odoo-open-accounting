# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import fields, models

from . import filing


class AccountMove(models.Model):
    _inherit = "account.move"

    def _pan_without_vat(self):
        """0% on a reverse charge or a sale within the EU needs the VAT number of the
        customer on the invoice (article 35a Wet OB). A credit note is always possible."""
        return self.filtered(
            lambda m: (
                m.state == "draft"
                and m.move_type == "out_invoice"
                and m.amount_total >= 0
                and m.company_id.root_id.chart_template == "nl"
                and not filing.vat_number(m.commercial_partner_id)
                and m.invoice_line_ids.tax_ids.filtered("pan_needs_vat")
            )
        )

    def _get_moves_requiring_confirmation(self):
        return super()._get_moves_requiring_confirmation() | self._pan_without_vat()

    def action_post(self):
        """The Confirm button, which has this context, asks. The person may go on."""
        if (
            not self.env.context.get("disable_abnormal_invoice_detection", True)
            and self._pan_without_vat()
        ):
            return self.action_validate_moves_with_confirmation()
        return super().action_post()

    def _post(self, soft=True):
        """What nobody confirmed waits in draft: the rest, a payment and its order go on"""
        if self.env.context.get("pan_without_vat"):
            return super()._post(soft)
        waiting = self._pan_without_vat()
        waiting._pan_ask_vat()
        return super(AccountMove, self - waiting)._post(soft)

    def _generate_and_send(self, *args, **kwargs):
        """Point of Sale sends an invoice right after it posts it. One that waits for a
        VAT number is not sent yet; an error here would stop the till."""
        ready = self - self._pan_without_vat()
        if self and not ready:
            return None
        return super(AccountMove, ready)._generate_and_send(*args, **kwargs)

    def _pan_ask_vat(self):
        for move in self.sudo():
            user = move.invoice_user_id or move.company_id._pan_accountant()
            move = move.with_context(lang=user.lang or self.env.lang)
            summary = move.env._("VAT number missing")
            if summary in move.activity_ids.mapped("summary"):
                continue
            taxes = move.invoice_line_ids.tax_ids.filtered("pan_needs_vat")
            move.activity_schedule(
                "mail.mail_activity_data_todo",
                summary=summary,
                note=move.env._(
                    "%(customer)s has no VAT number. %(tax)s needs one on the invoice.",
                    customer=move.commercial_partner_id.display_name,
                    tax=", ".join(taxes.mapped("name")),
                ),
                user_id=(user or self.env.ref("base.user_root")).id,
            )


class ValidateAccountMove(models.TransientModel):
    _inherit = "validate.account.move"

    pan_no_vat_partner_ids = fields.One2many(
        "res.partner", compute="_compute_pan_no_vat_partner_ids"
    )

    def _compute_pan_no_vat_partner_ids(self):
        for wizard in self:
            partners = wizard.move_ids._pan_without_vat().commercial_partner_id
            wizard.pan_no_vat_partner_ids = partners

    def validate_move(self):
        return super(
            ValidateAccountMove, self.with_context(pan_without_vat=True)
        ).validate_move()
