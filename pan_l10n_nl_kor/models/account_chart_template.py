# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import models

from odoo.addons.account.models.chart_template import template

from .. import kor

MODULE = "pan_l10n_nl_kor"


class AccountChartTemplate(models.AbstractModel):
    _inherit = "account.chart.template"

    @template("nl", "account.tax")
    def _get_pan_nl_kor_tax(self):
        return self._pan_kor_template("account.tax")

    @template("nl", "account.fiscal.position")
    def _get_pan_nl_kor_position(self):
        return self._pan_kor_template("account.fiscal.position")

    def _pan_kor_template(self, model):
        """These replace taxes of Dutch Bookkeeping, so not without those"""
        return self._pan_kor_data(model) if self._pan_tax_data() else {}

    def _pan_kor_data(self, model):
        data = self._parse_csv("nl", model, module=MODULE)
        if model == "account.tax":
            self._deref_account_tags("nl", data)
        return data

    def _load(self, template_code, company, install_demo, force_create=True):
        result = super()._load(template_code, company, install_demo, force_create)
        company._pan_kor_mark_turnover()
        return result

    def _pan_correct_company(self):
        result = super()._pan_correct_company()
        self._pan_kor_add_to_company()
        return result

    def _pan_kor_add_taxes(self, companies):
        """For a company that has the chart. Only adds: its own taxes stay as they are."""
        for company in companies.filtered(
            lambda c: c.chart_template == "nl" and not c.parent_id
        ):
            self.sudo().with_company(company).with_context(
                active_test=False,
                default_company_id=company.id,
                allowed_company_ids=company.ids,
                chart_template_load=True,
                lang="en_US",
                tracking_disable=True,
            )._pan_kor_add_to_company()

    def _pan_kor_add_to_company(self):
        def missing(model):
            return {
                xmlid: values
                for xmlid, values in self._pan_kor_data(model).items()
                if not self.ref(xmlid, raise_if_not_found=False)
            }

        self._load_data({"account.fiscal.position": missing("account.fiscal.position")})
        for tax, replaced in self._pan_create_taxes(missing("account.tax")).items():
            tax.original_tax_ids = replaced
        self.ref(kor.POSITION).invalidate_recordset(["tax_map"])
        self._load_translations(companies=self.env.company)
        self.env.company._pan_kor_mark_turnover()
