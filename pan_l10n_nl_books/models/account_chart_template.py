# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""The taxes of Odoo's Dutch chart, corrected to the official rules. What is new or
different is in data/template: a row there with an id of Odoo's has only the columns that
change. A new company gets them with its chart, one that has the chart already gets them
from _pan_correct_taxes, which leaves alone what somebody changed."""

from odoo import models
from odoo.tools import html2plaintext

from odoo.addons.account.models.chart_template import get_python_translation, template

MODULE = "pan_l10n_nl_books"
# Goods from outside the EU: the tax on the product, and its tax at 4a with an article 23
# permit. Without one it is GOODS_AT_CUSTOMS: the VAT is on the bill of the customs.
GOODS = {"btw_9_buy": "btw_E1_9", "btw_21_buy": "btw_E2"}
GOODS_AT_CUSTOMS = "pan_btw_invoer"
CUSTOMS_VAT = "pan_btw_douane"


class AccountChartTemplate(models.AbstractModel):
    _inherit = "account.chart.template"

    @template("nl", "account.tax")
    def _get_pan_nl_account_tax(self):
        return self._pan_tax_data()

    @template("nl", "account.tax.group")
    def _get_pan_nl_account_tax_group(self):
        return self._pan_tax_group_data()

    @template("nl", "res.company")
    def _get_pan_nl_res_company(self):
        """Entries that are there already may still have to be deleted"""
        if self.env.company.root_id._existing_accounting():
            return None
        return {self.env.company.id: {"restrictive_audit_trail": True}}

    def _pan_tax_group_data(self):
        return self._parse_csv("nl", "account.tax.group", module=MODULE)

    def _pan_tax_data(self):
        """As of a new company: no article 23 permit"""
        data = self._parse_csv("nl", "account.tax", module=MODULE)
        self._deref_account_tags("nl", data)
        for tax in GOODS.values():
            data[tax]["original_tax_ids"] = False
        return data

    # A company that has the chart already ------------------------------------

    def _pan_correct_taxes(self, companies):
        """Correct the taxes of the Dutch companies among them, once per version"""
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
            )._pan_correct_company()

    def _pan_refs(self, xmlids):
        taxes = self.env["account.tax"]
        for xmlid in (xmlids or "").split(","):
            taxes |= (xmlid and self.ref(xmlid, raise_if_not_found=False)) or taxes
        return taxes

    def _pan_correct_company(self):
        company = self.env.company
        has_entries = company._existing_accounting()
        ours, odoos = self._pan_tax_data(), self._parse_csv("nl", "account.tax")
        self._deref_account_tags("nl", odoos)
        # A copy of a tax is replaced by what replaces the tax: that is no change
        chart = self._pan_refs(",".join(odoos))
        kept = self.env["account.tax"]
        sources = {}
        for xmlid, values in ours.items():
            tax = self._pan_refs(xmlid)
            if xmlid not in odoos or not tax:
                continue
            odoo = odoos[xmlid]
            if "original_tax_ids" in values:
                now = tax.original_tax_ids & chart
                wanted = self._pan_refs(values["original_tax_ids"])
                with_permit = self._pan_refs(
                    ",".join(goods for goods, t in GOODS.items() if t == xmlid)
                )
                if now == self._pan_refs(odoo.get("original_tax_ids")):
                    sources[tax] = wanted | with_permit if has_entries else wanted
                elif now not in (wanted, wanted | with_permit):
                    kept |= tax
            if "repartition_line_ids" in values:
                kept |= self._pan_correct_tags(tax, values, odoo)
            if "invoice_legal_notes" in values:
                kept |= self._pan_correct_note(tax, values, odoo)
        new = {
            xmlid: values
            for xmlid, values in ours.items()
            if xmlid not in odoos and not self._pan_refs(xmlid)
        }
        if has_entries and GOODS_AT_CUSTOMS in new:
            new[GOODS_AT_CUSTOMS]["original_tax_ids"] = False
        gone = self._pan_gone_accounts(new)
        sources |= self._pan_create_taxes(new)
        for tax, wanted in sources.items():
            tax.original_tax_ids -= chart - wanted
        for tax, wanted in sources.items():
            tax._pan_replace(wanted)
        self._load_translations(companies=company)
        if not has_entries:
            company.restrictive_audit_trail = True
        company._pan_tell_accountant(kept, bool(new) and has_entries, gone)

    def _pan_gone_accounts(self, new):
        """["tax: account"] of the accounts that somebody deleted"""
        accounts = self._parse_csv("nl", "account.account")
        gone = {}
        for values in new.values():
            for _command, _id, line in values["repartition_line_ids"]:
                account = line.get("account_id")
                if account and not self.ref(account, raise_if_not_found=False):
                    code, name = accounts[account]["code"], accounts[account]["name"]
                    gone[f"{values['name']}: {code} {name}"] = True
        return list(gone)

    def _pan_create_taxes(self, new):
        """Without the taxes they replace: {tax: those}"""
        names = {
            (tax.name, tax.type_tax_use)
            for tax in self.env["account.tax"].search(
                [("company_id", "=", self.env.company.id)]
            )
        }
        replaced = {}
        for xmlid, values in new.items():
            replaced[xmlid] = values.pop("original_tax_ids", False)
            name, number = values["name"], 2
            while (values["name"], values["type_tax_use"]) in names:
                values["name"] = f"{name} ({number})"
                number += 1
            values["fiscal_position_ids"] = ",".join(
                position
                for position in values.get("fiscal_position_ids", "").split(",")
                if position and self.ref(position, raise_if_not_found=False)
            )
        groups = {
            xmlid: values
            for xmlid, values in self._pan_tax_group_data().items()
            if new and not self.ref(xmlid, raise_if_not_found=False)
        }
        self._load_data({"account.tax.group": groups, "account.tax": new})
        return {self.ref(xmlid): self._pan_refs(r) for xmlid, r in replaced.items()}

    def _pan_correct_tags(self, tax, values, odoo):
        """Give the tax back when somebody changed its grids"""

        def template_tags(data):
            tags = self.env["account.account.tag"]
            return [
                (
                    line["document_type"],
                    line["repartition_type"],
                    tags.browse(line["tag_ids"][0][2]) if line.get("tag_ids") else tags,
                )
                for _command, _id, line in data["repartition_line_ids"]
            ]

        lines = (
            tax.invoice_repartition_line_ids.sorted()
            | tax.refund_repartition_line_ids.sorted()
        )
        now = [(ln.document_type, ln.repartition_type, ln.tag_ids) for ln in lines]
        wanted = template_tags(values)
        if now == template_tags(odoo):
            for line, (_document, _kind, tags) in zip(lines, wanted, strict=True):
                if line.tag_ids != tags:
                    line.tag_ids = tags
        elif now != wanted:
            return tax
        return tax.browse()

    def _pan_correct_note(self, tax, values, odoo):
        """Give the tax back when somebody changed its legal note, in any language"""
        old, new = odoo.get("invoice_legal_notes") or "", values["invoice_legal_notes"]
        texts = set()
        for lang, _name in self.env["res.lang"].get_installed():
            text = html2plaintext(tax.with_context(lang=lang).invoice_legal_notes or "")
            if text.strip() == (get_python_translation("l10n_nl", lang, old) or old):
                text = old
            texts.add(text.strip())
        if texts == {old}:
            for lang, _name in self.env["res.lang"].get_installed():
                tax.with_context(lang=lang).invoice_legal_notes = new
        elif texts != {new}:
            return tax
        return tax.browse()
