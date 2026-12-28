# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import Command, api, fields, models


class FiscalPosition(models.Model):
    _inherit = "account.fiscal.position"

    pan_vat_group = fields.Boolean(
        string="Within a VAT Group", readonly=True, copy=False
    )

    @api.model
    def _get_fiscal_position(self, partner, delivery=None):
        """Automatic for who is in the same VAT group on that day. What somebody chose on
        the contact goes first, as always."""
        company = self.env.company
        if partner:
            chosen = partner.with_company(company).property_account_position_id
            day = self.env.context.get("pan_vat_group_day")
            day = day or fields.Date.context_today(self)
            Group = self.env["pan.l10n.nl.vat.group"]
            if not chosen and Group._pan_between_members(company, partner, day):
                return company._pan_vat_group_position()
        return super()._get_fiscal_position(partner, delivery=delivery)

    def map_tax(self, taxes):
        """Every tax, also one that was made later"""
        if len(self) == 1 and self.pan_vat_group:
            use = {tax.type_tax_use: tax for tax in self.tax_ids}
            return self.env["account.tax"].union(
                *[use.get(tax.type_tax_use, tax) for tax in taxes]
            )
        return super().map_tax(taxes)


class ResCompany(models.Model):
    _inherit = "res.company"

    def _pan_vat_group_position(self):
        self.ensure_one()
        Position = self.env["account.fiscal.position"].sudo()
        return Position.search(
            [("company_id", "=", self.sudo().root_id.id), ("pan_vat_group", "=", True)],
            limit=1,
        ).sudo(False)

    def _pan_make_vat_group_position(self):
        """A fiscal position with 0% taxes that are in no box of the return"""
        self.ensure_one()
        if self._pan_vat_group_position():
            return
        # Whoever makes the group need not have this company selected
        company = self.sudo().root_id
        env = self.env(
            su=True, context={**self.env.context, "allowed_company_ids": company.ids}
        )
        company = company.with_env(env)
        Tax = env["account.tax"].with_company(company)
        group = (
            env["account.chart.template"]
            .with_company(company)
            .ref("tax_group_0", raise_if_not_found=False)
        )
        position = env["account.fiscal.position"].create(
            {
                "name": self.env._("VAT group"),
                "company_id": company.id,
                "pan_vat_group": True,
                "auto_apply": False,
            }
        )
        nl = env.ref("base.nl")
        for use in ("sale", "purchase"):
            others = Tax.search(
                [
                    ("company_id", "=", company.id),
                    ("type_tax_use", "=", use),
                    ("country_id", "=", nl.id),
                ]
            )
            values = {
                "name": self.env._("0% VAT group"),
                "description": self.env._("Within the VAT group"),
                "invoice_label": self.env._("Within the VAT group"),
                "amount": 0,
                "amount_type": "percent",
                "type_tax_use": use,
                "company_id": company.id,
                "country_id": nl.id,
                "fiscal_position_ids": [Command.set(position.ids)],
                "original_tax_ids": [Command.set(others.ids)],
            }
            if group:
                values["tax_group_id"] = group.id
            Tax.create(values)
