# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

import logging

from markupsafe import Markup

from odoo import SUPERUSER_ID, Command, api, fields, models

from .account_chart_template import GOODS, GOODS_AT_CUSTOMS

_logger = logging.getLogger(__name__)


class ResCompany(models.Model):
    _inherit = "res.company"

    # Read from the taxes, so the setting always says what a bill does.
    pan_article_23 = fields.Boolean(
        string="Article 23 Permit",
        compute="_compute_pan_article_23",
        inverse="_inverse_pan_article_23",
        help="VAT on goods from outside the EU is reported on the VAT return (4a) "
        "instead of paid at customs.",
    )

    def _pan_goods_taxes(self):
        """[(tax on the product, its tax at 4a, its tax without a permit)]"""
        self.ensure_one()
        root = self.root_id
        if root.chart_template != "nl":
            return []
        ref = self.env["account.chart.template"].sudo().with_company(root).ref
        customs = ref(GOODS_AT_CUSTOMS, raise_if_not_found=False)
        taxes = [
            (
                ref(goods, raise_if_not_found=False),
                ref(at_4a, raise_if_not_found=False),
                customs,
            )
            for goods, at_4a in GOODS.items()
        ]
        return [found for found in taxes if all(found)]

    def _pan_has_permit(self):
        return any(
            goods in at_4a.original_tax_ids
            for goods, at_4a, _customs in self._pan_goods_taxes()
        )

    @api.depends("chart_template", "parent_id")
    def _compute_pan_article_23(self):
        for company in self:
            company.pan_article_23 = company._pan_has_permit()

    def _inverse_pan_article_23(self):
        for company in self:
            permit = company.pan_article_23
            if permit == company._pan_has_permit():
                continue
            for goods, at_4a, customs in company._pan_goods_taxes():
                old, new = (customs, at_4a) if permit else (at_4a, customs)
                old.original_tax_ids = [Command.unlink(goods.id)]
                new._pan_replace(goods)

    def _pan_accountant(self):
        """The first accounting administrator who has this company"""
        self.ensure_one()
        return self.env.ref("account.group_account_manager").all_user_ids.filtered(
            lambda u: u.active and u.id != SUPERUSER_ID and self in u.company_ids
        )[:1]

    def _pan_tell_accountant(self, kept, asks_permit, gone):
        """One activity with what an upgrade did not decide"""
        self.ensure_one()
        journal = self.env["account.journal"].search(
            [("company_id", "=", self.id), ("type", "=", "sale")], limit=1
        )
        user = self._pan_accountant()
        if not journal or not user:
            _logger.warning(
                "Company %s has no sales journal or no accounting administrator to "
                "tell: check its VAT taxes. Changed by somebody, so not corrected: %s. "
                "Without their account: %s",
                self.id,
                kept.ids,
                gone,
            )
            return
        self = self.with_context(lang=user.lang)  # noqa: PLW0642
        lines = []
        if asks_permit and self._pan_has_permit():
            lines.append(
                self.env._(
                    "Goods from outside the EU are at 4a, which needs an article 23 "
                    "permit. Without one, switch off Article 23 Permit in the Settings."
                )
            )
        if kept:
            lines.append(
                self.env._(
                    "These taxes were not corrected, because somebody changed them: "
                    "%(taxes)s",
                    taxes=", ".join(kept.mapped("name")),
                )
            )
        if gone:
            lines.append(
                self.env._(
                    "These accounts are not in the chart of accounts, so choose "
                    "another one on the tax: %(accounts)s",
                    accounts=", ".join(gone),
                )
            )
        if not self.restrictive_audit_trail:
            lines.append(
                self.env._("Restrictive Audit Trail is off, because there are entries.")
            )
        summary = self.env._("Check the VAT taxes")
        known = [
            ("res_model", "=", "account.journal"),
            ("res_id", "=", journal.id),
            ("summary", "=", summary),
        ]
        if not lines or self.env["mail.activity"].search_count(known, limit=1):
            return
        journal.activity_schedule(
            "mail.mail_activity_data_todo",
            summary=summary,
            note=Markup("<ul>%s</ul>")
            % Markup().join(Markup("<li>%s</li>") % line for line in lines),
            user_id=user.id,
        )


class ResConfigSettings(models.TransientModel):
    _inherit = "res.config.settings"

    pan_article_23 = fields.Boolean(related="company_id.pan_article_23", readonly=False)
