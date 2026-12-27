# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""The Belgian VAT return of a month or a quarter.

A draft is computed from the tax grids on the journal items. Closing keeps its amounts,
links its entries, books the closing entry and locks the period. A return that was filed
can be corrected: that is a new one for the same period, which replaces it."""

from odoo import api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.fields import Domain
from odoo.tools import SQL
from odoo.tools.misc import format_date

from . import grids


def _periods():
    months = [(f"{n}m", f"{n:02d}") for n in range(1, 13)]
    return months + [(f"{n}q", f"Q{n}") for n in range(1, 5)]


class VatReturn(models.Model):
    _name = "pan.l10n.be.vat.return"
    _description = "Belgian VAT Return"
    _inherit = ["mail.thread"]
    _order = "date_from desc, id desc"
    _check_company_auto = True

    name = fields.Char(compute="_compute_name", store=True)
    company_id = fields.Many2one(
        "res.company",
        required=True,
        index=True,
        default=lambda self: self._default_company(),
    )
    currency_id = fields.Many2one(related="company_id.currency_id")
    year = fields.Integer(
        required=True, default=lambda self: self._default_period()[0], tracking=True
    )
    period = fields.Selection(
        lambda self: self._selection_period(),
        required=True,
        default=lambda self: self._default_period()[1],
        tracking=True,
    )
    date_from = fields.Date(compute="_compute_dates", store=True)
    date_to = fields.Date(compute="_compute_dates", store=True)
    deadline = fields.Date(compute="_compute_dates", store=True)
    state = fields.Selection(
        [("draft", "Draft"), ("closed", "Closed"), ("filed", "Filed")],
        string="Status",
        default="draft",
        required=True,
        readonly=True,
        copy=False,
        tracking=True,
    )
    line_ids = fields.One2many(
        "pan.l10n.be.vat.return.line", "return_id", readonly=True
    )
    balance = fields.Monetary(compute="_compute_balance")
    amount_to_pay = fields.Monetary(
        string="VAT Due to the State", compute="_compute_balance"
    )
    amount_to_receive = fields.Monetary(
        string="Amount Due by the State", compute="_compute_balance"
    )
    has_listing = fields.Boolean(compute="_compute_balance")
    can_correct = fields.Boolean(compute="_compute_can_correct")
    include_earlier = fields.Boolean(
        string="Include Earlier Entries",
        help="Entries from before this period that are on no return.",
    )
    replaces_id = fields.Many2one(
        "pan.l10n.be.vat.return", string="Corrects", readonly=True, copy=False
    )
    replaced_by_ids = fields.One2many(
        "pan.l10n.be.vat.return", "replaces_id", string="Corrected by"
    )
    closed_on = fields.Datetime(readonly=True, copy=False)
    filed_on = fields.Date(copy=False, tracking=True)

    # Two people who make the same return at once
    _one_per_period = models.UniqueIndex(
        "(company_id, date_from, date_to) WHERE replaces_id IS NULL",
        "There is a return for this period already.",
    )
    _one_correction = models.UniqueIndex(
        "(replaces_id) WHERE replaces_id IS NOT NULL",
        "This return is being corrected already.",
    )

    # Period ------------------------------------------------------------------

    @api.model
    def _selection_period(self):
        return [
            (
                key,
                format_date(
                    self.env, f"2000-{int(key[:-1]):02d}-01", date_format="LLLL"
                )
                if key[-1] == "m"
                else self.env._("Quarter %s", key[:-1]),
            )
            for key, _name in _periods()
        ]

    @api.model
    def _default_company(self):
        companies = self.env.company | self.env.companies
        return companies.filtered(lambda c: c._pan_files_be_vat())[:1] or (
            self.env.company
        )

    @api.model
    def _default_period(self):
        """What follows the last return, or the lock date. Else the last period over."""
        company = self.env["res.company"].browse(
            self.env.context.get("default_company_id")
        )
        company = company or self._default_company()
        periodicity = company.pan_be_vat_periodicity or "quarter"
        last = self.search(
            [("company_id", "=", company.id)], order="date_to desc", limit=1
        )
        known = last.date_to or company.sudo().tax_lock_date
        today = fields.Date.context_today(self)
        # After a return always the next period, also when that is not over: any other one
        # is there already
        if last or known and known < today:
            return grids.period_of(fields.Date.add(known, days=1), periodicity)
        first = grids.days_of(*grids.period_of(today, periodicity))[0]
        return grids.period_of(fields.Date.subtract(first, days=1), periodicity)

    @api.depends("year", "period")
    def _compute_dates(self):
        for record in self:
            valid = record.period and 2000 <= record.year <= 2100
            record.date_from, record.date_to = (
                grids.days_of(record.year, record.period) if valid else (False, False)
            )
            record.deadline = (
                grids.deadline_of(record.year, record.period) if valid else False
            )

    @api.depends("year", "period", "replaces_id")
    def _compute_name(self):
        for record in self:
            number = (record.period or "")[:-1]
            kind = f"{int(number):02d}" if number else ""
            if record.period and record.period[-1] == "q":
                kind = f"Q{number}"
            corrections, before = 0, record.replaces_id
            while before:
                corrections, before = corrections + 1, before.replaces_id
            record.name = f"{record.year}/{kind}" + (
                f" ({corrections})" if corrections else ""
            )

    @api.constrains("filed_on")
    def _check_filed_on(self):
        for record in self:
            if record.filed_on and record.filed_on > fields.Date.context_today(record):
                raise ValidationError(self.env._("Filed On cannot be in the future."))

    @api.constrains("year", "period", "company_id")
    def _check_period(self):
        for record in self:
            if not record.date_from:
                raise ValidationError(self.env._("Choose a year from 2000 to 2100."))
            if not record.company_id._pan_files_be_vat():
                raise ValidationError(
                    self.env._(
                        "%s files no Belgian VAT return.",
                        record.company_id.display_name,
                    )
                )
            other = self.search(
                [
                    ("company_id", "=", record.company_id.id),
                    ("id", "not in", (record | record._chain()).ids),
                    ("replaces_id", "=", False),
                    ("date_from", "<=", record.date_to),
                    ("date_to", ">=", record.date_from),
                ],
                limit=1,
            )
            if other and not record.replaces_id:
                raise ValidationError(
                    self.env._("Return %s has days of this period already.", other.name)
                )

    # Which entries -----------------------------------------------------------

    def _chain(self):
        """This return and the ones it corrects"""
        chain, before = self, self.replaces_id
        while before:
            chain, before = chain | before, before.replaces_id
        return chain

    def _base_domain(self):
        return (
            Domain("company_id", "in", self.company_id._pan_be_vat_group().ids)
            & Domain("parent_state", "=", "posted")
            & Domain(self.env["account.move.line"]._get_tax_exigible_domain())
        )

    def _days_domain(self):
        return Domain("date", ">=", self.date_from) & Domain("date", "<=", self.date_to)

    def _entries_domain(self):
        """The items of this return: its own once it is closed, before that also what is
        in the period and on no return."""
        self.ensure_one()
        domain = self._base_domain()
        linked = Domain("move_id.pan_be_vat_return_id", "in", self._chain().ids)
        if self.state != "draft":
            return domain & linked
        # An entry that got a later day while its return is corrected is not on it
        linked &= Domain("date", "<=", self.date_to)
        free = self._days_domain()
        if self.include_earlier:
            free |= self._earlier_domain()
        free &= Domain("move_id.pan_be_vat_return_id", "=", False)
        return domain & (linked | free)

    def _earlier_domain(self):
        """What can have been missed. The books start with the first return here: what is
        older was reported elsewhere, unless it was entered after that return."""
        first = self.search(
            [
                ("company_id", "=", self.company_id.id),
                ("state", "!=", "draft"),
                ("date_from", "<", self.date_from),
            ],
            order="date_from, id",
            limit=1,
        )
        if not first:
            return Domain.FALSE
        domain = Domain("date", "<", self.date_from) & (
            Domain("date", ">=", first.date_from)
            | Domain("move_id.create_date", ">", first.closed_on)
        )
        # What is on another return that is still open is not missed
        for other in self.search(
            [
                ("company_id", "=", self.company_id.id),
                ("state", "=", "draft"),
                ("date_to", "<", self.date_from),
            ]
        ):
            domain &= ~other._days_domain()
        return domain

    def _tags(self, names=None):
        """{tax grid: grid of the return} of Belgium, whatever other country has a grid
        with the same name"""
        tags = (
            self.env["account.account.tag"]
            .sudo()
            .with_context(active_test=False, lang="en_US")
            .search(
                [
                    ("applicability", "=", "taxes"),
                    ("country_id.code", "=", "BE"),
                    ("name", "in", list(names or grids.TAGS)),
                ]
            )
        )
        return {tag.id: grids.TAGS[tag.name] for tag in tags}

    def _negative_moves(self, codes):
        """The entries that bring these grids below zero"""
        tags = {tag: g for tag, g in self._tags().items() if g.code in codes}
        found = self.env["account.move"]
        for move, tag, balance in (
            self.env["account.move.line"]
            .sudo()
            ._read_group(
                self._entries_domain() & Domain("tax_tag_ids", "in", list(tags)),
                ["move_id", "tax_tag_ids"],
                ["balance:sum"],
            )
        ):
            if tag.id in tags and tags[tag.id].sign * balance < 0:
                found |= move
        return found.sudo(False)

    def _items(self, names=None):
        domain = self._entries_domain() & Domain(
            "tax_tag_ids", "in", list(self._tags(names))
        )
        return self.env["account.move.line"].sudo().search(domain).sudo(False)

    def _per_grid(self, domain):
        """{grid: amount} with the sign it has on the return"""
        tags = self._tags()
        amounts = dict.fromkeys(grids.GRIDS, 0.0)
        groups = (
            self.env["account.move.line"]
            .sudo()
            ._read_group(
                domain & Domain("tax_tag_ids", "in", list(tags)),
                ["tax_tag_ids"],
                ["balance:sum"],
            )
        )
        for tag, balance in groups:
            if tag.id in tags:
                grid = tags[tag.id]
                amounts[grid.code] += grid.sign * balance
        return {code: grids.cents(amount) for code, amount in amounts.items()}

    # Amounts -----------------------------------------------------------------

    def _previous(self):
        """The return before this one, in its last version"""
        return self.search(
            [
                ("company_id", "=", self.company_id.id),
                ("date_to", "=", fields.Date.subtract(self.date_from, days=1)),
                ("state", "!=", "draft"),
            ],
            order="id desc",
            limit=1,
        )

    def _figures(self):
        """[values of a line]: what the return is now"""
        self.ensure_one()
        books = self._per_grid(self._entries_domain())
        before = {
            line.grid: line.amount_carried
            for line in self._previous().line_ids
            if line.amount_carried
        }
        values, amounts = [], {}
        for number, (_name, frame) in enumerate(grids.FRAMES):
            values.append({"sequence": number * 100})
            for index, grid in enumerate(frame, 1):
                total = grids.cents(books[grid.code] + before.get(grid.code, 0.0))
                carried = total if grid.carry and total < 0 else 0.0
                amounts[grid.code] = total - carried
                values.append(
                    {
                        "sequence": number * 100 + index,
                        "grid": grid.code,
                        "amount_books": books[grid.code],
                        "amount_before": before.get(grid.code, 0.0),
                        "amount": total - carried,
                        "amount_carried": carried,
                    }
                )
        due, last = grids.balance(amounts), len(grids.FRAMES) * 100
        values.append({"sequence": last})
        values.append({"sequence": last + 1, "grid": "71", "amount": max(due, 0.0)})
        values.append({"sequence": last + 2, "grid": "72", "amount": max(-due, 0.0)})
        return values

    def _intra_total(self):
        """What the intra-Community listing of the period should add up to"""
        amounts = self._amounts()
        return grids.cents(
            amounts.get("44", 0.0) + amounts.get("46", 0.0) - amounts.get("48", 0.0)
        )

    def action_open_listing(self):
        self.ensure_one()
        self.check_access("read")
        return self.env["partner.vat.intra"].action_open_period(
            self.company_id, self.date_from, self.date_to
        )

    def _amounts(self):
        """{grid: amount} on the return as it is kept"""
        self.ensure_one()
        return {line.grid: line.amount for line in self.line_ids if line.grid}

    @api.depends("line_ids.amount")
    def _compute_balance(self):
        for record in self:
            amounts = record._amounts()
            record.amount_to_pay = amounts.get("71", 0.0)
            record.amount_to_receive = amounts.get("72", 0.0)
            record.balance = record.amount_to_pay - record.amount_to_receive
            record.has_listing = any(amounts.get(code) for code in ("44", "46", "48"))

    def action_update(self):
        for record in self:
            record.check_access("write")
            if record.state != "draft":
                raise UserError(self.env._("Return %s is closed.", record.name))
            record.sudo().line_ids.unlink()
            record.sudo().line_ids = [
                fields.Command.create(values) for values in record._figures()
            ]
        self.invalidate_recordset()
        return True

    def _is_stale(self):
        """Would Update give other amounts than the ones on the screen?"""
        self.ensure_one()
        now = {
            values["grid"]: (values["amount"], values.get("amount_carried", 0.0))
            for values in self._figures()
            if "grid" in values
        }
        kept = {
            line.grid: (line.amount, line.amount_carried)
            for line in self.line_ids
            if line.grid
        }
        return now.keys() != kept.keys() or any(
            abs(a - b) > 0.001
            for grid, amounts in now.items()
            for a, b in zip(amounts, kept[grid], strict=True)
        )

    # Create, change, delete --------------------------------------------------

    # What the buttons keep: not for an import or a form that sends it along
    _OURS = {
        "name",
        "date_from",
        "date_to",
        "deadline",
        "state",
        "replaces_id",
        "replaced_by_ids",
        "closed_on",
        "closing_move_id",
        "lock_date_before",
        "current_item_ids",
        "taken_back_ids",
        "changes_seen",
        "open_when_closed",
        "xml_file",
        "xml_name",
        "xml_check",
        "xml_errors",
    }

    def _check_ours(self, vals):
        if self._OURS & vals.keys() and not self.env.su:
            raise UserError(self.env._("Use the buttons of the return."))

    @api.model_create_multi
    def create(self, vals_list):
        defaults = self.env["ir.default"]._get_model_defaults(self._name) | {
            key.removeprefix("default_"): value
            for key, value in self.env.context.items()
            if key.startswith("default_")
        }
        for vals in [*vals_list, defaults]:
            self._check_ours(vals)
        records = super().create(vals_list)
        records.action_update()
        return records

    def write(self, vals):
        period = {"year", "period", "company_id", "include_earlier"} & vals.keys()
        if period and any(record.state != "draft" for record in self):
            raise UserError(self.env._("Set the return to draft first."))
        if {"year", "period", "company_id"} & vals.keys() and self.replaces_id:
            raise UserError(
                self.env._("A correction has the period of the return it corrects.")
            )
        self._check_ours(vals)
        res = super().write(vals)
        if period:
            self.action_update()
        return res

    @api.ondelete(at_uninstall=False)
    def _unlink_except_closed(self):
        for record in self:
            if record.state != "draft":
                raise UserError(
                    self.env._(
                        "Return %s is closed. Set it to draft first.", record.name
                    )
                )

    def copy(self, default=None):
        raise UserError(self.env._("A period has one return."))

    def _link_entries(self):
        """On the entries, without a write on each: they are posted, and nothing about
        them changes. What an earlier version of this return has stays there."""
        self.ensure_one()
        moves = (
            self.env["account.move.line"]
            .sudo()
            ._search(
                self._entries_domain()
                & (
                    Domain("tax_tag_ids", "in", list(self._tags()))
                    | self._vat_items_domain()
                )
            )
        )
        self.env.flush_all()
        self.env.cr.execute(
            SQL(
                """UPDATE account_move SET pan_be_vat_return_id = %s
                    WHERE pan_be_vat_return_id IS NULL
                      AND id IN (SELECT move_id FROM account_move_line WHERE id IN %s)""",
                self.id,
                moves.subselect(),
            )
        )
        # What got a later day is for the return of that day
        self.env.cr.execute(
            SQL(
                """UPDATE account_move SET pan_be_vat_return_id = NULL
                    WHERE pan_be_vat_return_id IN %s AND date > %s""",
                tuple(self._chain().ids),
                self.date_to,
            )
        )
        self.env["account.move"].invalidate_model(["pan_be_vat_return_id"])

    def _unlink_entries(self):
        """What an earlier version of this return has stays there"""
        self.env.flush_all()
        self.env.cr.execute(
            SQL(
                "UPDATE account_move SET pan_be_vat_return_id = NULL"
                " WHERE pan_be_vat_return_id = %s",
                self.id,
            )
        )
        self.env["account.move"].invalidate_model(["pan_be_vat_return_id"])
