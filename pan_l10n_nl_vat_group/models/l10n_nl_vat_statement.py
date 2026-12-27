# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from datetime import date, timedelta

from odoo import Command, api, fields, models
from odoo.fields import Domain
from odoo.tools import format_date


class VatStatement(models.Model):
    _inherit = "l10n.nl.vat.statement"

    pan_vat_group_id = fields.Many2one(
        "pan.l10n.nl.vat.group",
        string="VAT Group",
        readonly=True,
        copy=False,
        ondelete="restrict",
        index="btree_not_null",
    )
    pan_vat_group_number = fields.Char(related="pan_vat_group_id.vat")

    # Who is on it ----------------------------------------------------------------------

    def _pan_set_companies(self):
        """The members in these days. A return that was posted keeps what it had."""
        Group = self.env["pan.l10n.nl.vat.group"].sudo()
        for statement in self.filtered(lambda st: st.state == "draft"):
            group = Group.search([("company_id", "=", statement.company_id.id)])
            if not group:
                if statement.pan_vat_group_id:
                    statement.sudo().write(
                        {
                            "pan_vat_group_id": False,
                            "multicompany_fiscal_unit": False,
                            "fiscal_unit_company_ids": [Command.clear()],
                        }
                    )
                super(VatStatement, statement)._pan_set_companies()
                continue
            statement.invalidate_recordset(["fiscal_unit_company_ids"])
            companies = statement._pan_group_companies(group)
            others = companies - statement.company_id
            statement.sudo().write(
                {
                    "pan_vat_group_id": group.id,
                    "multicompany_fiscal_unit": bool(others),
                    "fiscal_unit_company_ids": [Command.set(others.ids)],
                    "pan_branch_ids": [Command.clear()],
                }
            )
            statement.invalidate_recordset(["fiscal_unit_company_ids"])

    def _pan_group_companies(self, group):
        """In the group in these days, or left before it with something that came late"""
        found = self.env["res.company"]
        if not group:
            return found
        for companies, _start, _end in group._pan_periods(self.from_date, self.to_date):
            found |= companies.sudo(False)
        since = self.sudo()._pan_before()
        for companies, start, end in group._pan_periods(date.min, self.to_date):
            left = companies.sudo(False) - found
            if left and since:
                late = (
                    Domain("company_id", "in", left.ids)
                    & Domain("l10n_nl_vat_statement_id", "=", False)
                    & Domain("parent_state", "=", "posted")
                    & Domain("tax_tag_ids", "in", list(self._get_tags_map()))
                    & self._pan_between(start, end)
                    & since
                )
                if self.env["account.move.line"].sudo().search_count(late, limit=1):
                    found |= left
        return found

    def write(self, vals):
        res = super().write(vals)
        if {"from_date", "to_date"} & set(vals):
            self._pan_set_companies()
        return res

    def _pan_company_domain(self):
        """A company that joined or left on the way is on the return of the group for its
        days in the group, and on its own return for the others."""
        if not self.from_date or not self.to_date:
            return super()._pan_company_domain()
        if group := self.pan_vat_group_id:
            return Domain.OR(
                Domain("company_id", "in", companies.ids)
                & self._pan_between(start, end)
                for companies, start, end in group._pan_periods()
                if set(companies.ids) & set(self._get_company_ids_full_list())
            )
        domain = super()._pan_company_domain()
        for _group, start, end in self._pan_other_groups():
            before = self._pan_days(Domain("date", "<", start))
            after = self._pan_days(Domain("date", ">", end))
            domain &= (before | after) if end != date.max else before
        return domain

    def _pan_posted_for(self):
        """A company that joined or left on the way files the other days itself"""

        def covers(statement):
            first = max(statement.from_date, self.from_date)
            last = min(statement.to_date, self.to_date)
            return any(
                self.company_id.id in companies.ids and start <= first and last <= end
                for companies, start, end in statement.pan_vat_group_id._pan_periods()
            )

        return (
            super()
            ._pan_posted_for()
            .filtered(
                lambda st: (
                    st.company_id == self.company_id
                    or not st.pan_vat_group_id
                    or covers(st)
                )
            )
        )

    def _pan_drafts(self):
        """The same for what is not posted yet"""

        def on_this_return(move):
            day = move.invoice_date if self.is_invoice_basis else move.date
            if group := self.pan_vat_group_id:
                return move.company_id in group._pan_on(day)
            return not any(s <= day <= e for _group, s, e in self._pan_other_groups())

        return super()._pan_drafts().filtered(on_this_return)

    def _pan_between(self, start, end):
        domain = Domain.TRUE
        if start != date.min:
            domain &= self._pan_days(Domain("date", ">=", start))
        if end != date.max:
            domain &= self._pan_days(Domain("date", "<=", end))
        return domain

    def _pan_other_groups(self):
        """[(group, from, to)] this company is in, and another one files for"""
        return [
            spell
            for spell in self.env["pan.l10n.nl.vat.group"]._pan_group_of(
                self.company_id
            )
            if spell[0].company_id != self.company_id
        ]

    def _pan_last_day(self, company):
        last = super()._pan_last_day(company)
        if group := self.pan_vat_group_id:
            ends = [
                end
                for companies, _start, end in group._pan_periods(date.min, last)
                if company.id in companies.ids
            ]
            return max(ends, default=last)
        for _group, start, end in self._pan_other_groups():
            if start <= last <= end:
                return start - timedelta(days=1)
        return last

    @api.depends("company_id", "from_date", "to_date")
    def _compute_parent_statement_id(self):
        """OCA looks at branches only"""
        res = super()._compute_parent_statement_id()
        for statement in self:
            if statement.parent_id or not (statement.from_date and statement.to_date):
                continue
            for group, start, end in statement._pan_other_groups():
                if start <= statement.from_date and statement.to_date <= end:
                    statement.parent_id = self.sudo().search(
                        [
                            ("pan_vat_group_id", "=", group.id),
                            ("from_date", "=", statement.from_date),
                            ("to_date", "=", statement.to_date),
                        ],
                        limit=1,
                    )
        return res

    # Checks ----------------------------------------------------------------------------

    def _pan_checks(self):
        messages = super()._pan_checks()
        if not self.line_ids:
            return messages
        for group, start, end in self._pan_other_groups():
            if start <= self.to_date and end >= self.from_date:
                messages.append(
                    self.env._(
                        "In VAT group %(group)s from %(day)s. What is dated then is on "
                        "the return of %(company)s.",
                        group=group.name,
                        day=format_date(self.env, max(start, self.from_date)),
                        company=group.company_id.name,
                    )
                )
        return messages + self._pan_check_between_members()

    def _pan_check_between_members(self):
        """VAT where there should be none, and none where there should be"""
        items = self._get_all_statement_move_lines()
        Group = self.env["pan.l10n.nl.vat.group"]
        if not Group._pan_group_of(self.company_id):
            return []
        boxes = set(self._get_tags_map())
        with_vat = without = self.env["account.move"]
        known = {}
        for item in items:
            move = item.move_id
            if move not in known:
                known[move] = Group._pan_between_members(
                    move.company_id,
                    move.commercial_partner_id,
                    move.invoice_date or move.date,
                )
            if known[move] and boxes & set(item.tax_tag_ids.ids):
                with_vat |= move
            elif not known[move] and item.tax_ids.fiscal_position_ids.filtered(
                "pan_vat_group"
            ):
                without |= move
        messages = []
        if with_vat:
            messages.append(
                self.env._(
                    "VAT between members of the VAT group: %s.",
                    self._pan_names(with_vat),
                )
            )
        if without:
            messages.append(
                self.env._(
                    "VAT group tax for a contact that was not in the group: %s.",
                    self._pan_names(without),
                )
            )
        return messages
