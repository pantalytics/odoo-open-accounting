# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from collections import defaultdict
from datetime import timedelta

from dateutil.relativedelta import relativedelta

from odoo import Command, api, fields, models
from odoo.exceptions import UserError
from odoo.tools import format_date

ACCOUNTS = ("long_term_account_id", "short_term_account_id", "interest_account_id")
METHODS = [
    ("annuity", "Equal Payments"),
    ("linear", "Equal Principal"),
    ("bullet", "Principal at the End"),
]
PERIODS = [
    ("1", "Monthly"),
    ("3", "Quarterly"),
    ("6", "Half-Yearly"),
    ("12", "Yearly"),
]
SET_AT_START = (*ACCOUNTS, "company_id", "journal_id", "amount", "date", "entries_from")


class PanLoan(models.Model):
    _name = "pan.loan"
    _description = "Loan"
    _inherit = ["pan.flow.fields", "mail.thread", "mail.activity.mixin"]
    _order = "date desc, id desc"
    _check_company_auto = True

    name = fields.Char(required=True, tracking=True)
    active = fields.Boolean(default=True)
    state = fields.Selection(
        [
            ("draft", "Draft"),
            ("running", "Running"),
            ("closed", "Closed"),
            ("cancel", "Cancelled"),
        ],
        default="draft",
        required=True,
        readonly=True,
        copy=False,
        tracking=True,
    )
    company_id = fields.Many2one(
        "res.company", required=True, default=lambda self: self.env.company, index=True
    )
    currency_id = fields.Many2one(related="company_id.currency_id")
    partner_id = fields.Many2one("res.partner", string="Lender", check_company=True)
    date = fields.Date(
        string="Start Date", required=True, default=fields.Date.context_today
    )
    entries_from = fields.Date(
        copy=False,
        help="No entries before this day. For a loan that was in the books already: "
        "all that is owed on this day stands on the long-term account.",
    )
    amount = fields.Monetary(string="Amount Borrowed", required=True, tracking=True)
    long_term_account_id = fields.Many2one(
        "account.account",
        string="Long-Term Account",
        domain="[('account_type', '=', 'liability_non_current')]",
        default=lambda self: self._default_from_last("long_term_account_id"),
        check_company=True,
    )
    short_term_account_id = fields.Many2one(
        "account.account",
        string="Short-Term Account",
        domain="[('account_type', '=', 'liability_current')]",
        default=lambda self: self._default_from_last("short_term_account_id"),
        check_company=True,
    )
    interest_account_id = fields.Many2one(
        "account.account",
        domain="[('internal_group', '=', 'expense')]",
        default=lambda self: self._default_from_last("interest_account_id"),
        check_company=True,
    )
    journal_id = fields.Many2one(
        "account.journal",
        domain="[('type', '=', 'general')]",
        compute="_compute_journal_id",
        store=True,
        readonly=False,
        precompute=True,
        check_company=True,
    )
    interest_rate = fields.Float(
        string="Yearly Interest", digits=(16, 4), readonly=True, tracking=True
    )
    method = fields.Selection(METHODS, default="annuity", readonly=True)
    months = fields.Selection(PERIODS, string="Payments", default="1", readonly=True)
    end_of_month = fields.Boolean(readonly=True)
    # What the entries were made from: the principal of each day, and what goes from the
    # long-term to the short-term account
    plan = fields.Json(readonly=True, copy=False)
    line_ids = fields.One2many("pan.loan.line", "loan_id", string="Schedule", copy=True)
    move_ids = fields.One2many("account.move", "pan_loan_id", string="Entries")
    move_count = fields.Integer(compute="_compute_move_count")
    principal_total = fields.Monetary(compute="_compute_totals")
    interest_total = fields.Monetary(string="Total Interest", compute="_compute_totals")
    difference = fields.Monetary(compute="_compute_totals")
    outstanding = fields.Monetary(
        string="Still Owed", compute="_compute_outstanding", search=False
    )
    end_date = fields.Date(compute="_compute_end_date", store=True)
    has_missing_entries = fields.Boolean(compute="_compute_has_missing_entries")

    _amount_positive = models.Constraint(
        "CHECK(amount > 0)", "The amount borrowed must be more than zero."
    )

    def _default_from_last(self, name):
        last = self.search([("company_id", "=", self.env.company.id)], limit=1)
        return last[name]

    @api.depends("company_id")
    def _compute_journal_id(self):
        Journal = self.env["account.journal"]
        for loan in self:
            if loan.journal_id.company_id not in loan.company_id.parent_ids:
                loan.journal_id = Journal.search(
                    [
                        *Journal._check_company_domain(loan.company_id),
                        ("type", "=", "general"),
                    ],
                    limit=1,
                )

    @api.depends("move_ids.state")
    def _compute_move_count(self):
        for loan in self:
            loan.move_count = len(
                loan.move_ids.filtered(lambda move: move.state != "cancel")
            )

    @api.depends("amount", "line_ids.principal", "line_ids.interest")
    def _compute_totals(self):
        for loan in self:
            loan.principal_total = sum(loan.line_ids.mapped("principal"))
            loan.interest_total = sum(loan.line_ids.mapped("interest"))
            loan.difference = loan.amount - loan.principal_total

    @api.depends("amount", "line_ids.principal", "line_ids.date", "state")
    @api.depends_context("tz")
    def _compute_outstanding(self):
        today = fields.Date.context_today(self)
        for loan in self:
            repaid = loan.line_ids.filtered(
                lambda line: line.date and line.date <= today
            )
            loan.outstanding = (
                0
                if loan.state == "cancel"
                else loan.amount - sum(repaid.mapped("principal"))
            )

    @api.depends("line_ids.date")
    def _compute_end_date(self):
        for loan in self:
            loan.end_date = max(
                filter(None, loan.line_ids.mapped("date")), default=False
            )

    @api.depends("state", "line_ids.move_id.state", "move_ids.state")
    def _compute_has_missing_entries(self):
        """Somebody deleted, cancelled or reversed an entry, or set it back to draft"""
        for loan in self:
            first = loan._pan_first_day() if loan.date else False
            loan.has_missing_entries = loan.state in ("running", "closed") and (
                any(
                    move.state == "draft" and move.auto_post == "no"
                    for move in loan.move_ids
                )
                or any(
                    not line.is_booked
                    and line.move_id.state != "draft"
                    and not loan.currency_id.is_zero(line.payment)
                    for line in loan.line_ids
                    if line.date and line.date >= first
                )
                or loan._pan_lacks_a_part()
            )

    def _pan_lacks_a_part(self):
        """What is due within a year has entries that belong to no payment too."""
        waiting = self.move_ids.filtered(
            lambda move: move.state == "draft" and move.auto_post == "at_date"
        )
        booked = self._pan_moved(self._pan_valid_moves() | waiting)
        plan = (self.plan or {}).get("moved")
        return plan is not None and not self.currency_id.is_zero(
            sum(plan.values()) - sum(booked.values())
        )

    # --- What may change, and when -------------------------------------------------

    def _pan_flow_fields(self):
        return super()._pan_flow_fields() | {"move_ids", "plan"}

    def write(self, vals):
        fixed = [name for name in SET_AT_START if name in vals]
        for loan in self.filtered(lambda loan: loan.state != "draft"):
            for name in fixed:
                field = self._fields[name]
                if field.convert_to_cache(vals[name], loan) != field.convert_to_cache(
                    loan[name], loan
                ):
                    raise UserError(
                        self.env._(
                            "%(loan)s has entries. Set it back to draft to change "
                            "%(field)s.",
                            loan=loan.display_name,
                            field=field._description_string(self.env),
                        )
                    )
        if "line_ids" not in vals:
            result = super().write(vals)
            if {"name", "partner_id"} & set(vals):
                self._pan_sync()
            return result
        result = super(PanLoan, self.with_context(pan_loan_sync_later=True)).write(vals)
        self._pan_sync()
        return result

    @api.ondelete(at_uninstall=False)
    def _unlink_except_in_the_books(self):
        for loan in self:
            if loan.state not in ("draft", "cancel"):
                raise UserError(
                    self.env._("Cancel %s before you delete it.", loan.display_name)
                )

    def copy_data(self, default=None):
        return [
            {**vals, "name": self.env._("%s (copy)", loan.name)}
            if "name" not in (default or {})
            else vals
            for loan, vals in zip(self, super().copy_data(default), strict=True)
        ]

    # --- Buttons ---------------------------------------------------------------------

    def action_confirm(self):
        self.check_access("write")
        for loan in self:
            if loan.state != "draft":
                raise UserError(
                    self.env._("%s is not a draft any more.", loan.display_name)
                )
            missing = [name for name in (*ACCOUNTS, "journal_id") if not loan[name]]
            if missing:
                labels = [
                    self._fields[name]._description_string(self.env) for name in missing
                ]
                raise UserError(self.env._("Fill in first: %s", ", ".join(labels)))
            if not loan.line_ids:
                raise UserError(self.env._("%s has no schedule.", loan.display_name))
            first_open = loan._pan_first_open_day()
            if loan._pan_first_day() < first_open:
                raise UserError(
                    self.env._(
                        "The books are locked up to %(lock)s. Let the entries start on "
                        "%(day)s or later.",
                        lock=format_date(self.env, first_open - timedelta(days=1)),
                        day=format_date(self.env, first_open),
                    )
                )
            loan.sudo().state = "running"
            loan._pan_set_up_short_term_account()
        self._pan_sync()

    def action_draft(self):
        for loan in self:
            loan._pan_check_draft()
        self._pan_undo()
        self.sudo().state = "draft"

    def action_cancel(self):
        self._pan_undo()
        self.sudo().state = "cancel"

    def action_make_missing(self):
        self.check_access("write")
        self._pan_sync()

    def action_view_moves(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "name": self.env._("Loan Entries"),
            "res_model": "account.move",
            "view_mode": "list,form",
            "views": [
                (self.env.ref("account.view_move_tree").id, "list"),
                (False, "form"),
            ],
            "domain": [("pan_loan_id", "=", self.id), ("state", "!=", "cancel")],
            "context": {"create": False},
        }

    # --- Entries ---------------------------------------------------------------------

    def _pan_check_draft(self):
        """The interest of a closed year would leave the books in this one, and a payment
        that is matched would be open again."""
        first_open = self._pan_first_open_day()
        moves = self.sudo().move_ids.filtered(lambda move: move.state == "posted")
        locked = moves.filtered(
            lambda move: (
                move.date < first_open
                and (
                    not move._pan_is_reversed()
                    or any(r.date >= first_open for r in move._pan_reversals())
                )
            )
        )
        if locked:
            raise UserError(
                self.env._(
                    "%(loan)s has entries up to %(day)s in a locked period. Use Compute "
                    "Schedule or Repay Early, or make a new loan.",
                    loan=self.display_name,
                    day=format_date(self.env, max(locked.mapped("date"))),
                )
            )
        matched = self.sudo().line_ids.filtered(
            lambda line: line.is_booked and line._pan_is_matched()
        )
        if matched:
            raise UserError(
                self.env._(
                    "Unreconcile these payments first: %s",
                    ", ".join(format_date(self.env, line.date) for line in matched),
                )
            )

    def _pan_set_up_short_term_account(self):
        """The payment of the bank is matched on it. What is due within a year is a
        current liability, and in a cash flow statement still financing. An account that
        says something else keeps that."""
        financing, *others = (
            self.env.ref(f"account.account_tag_{name}", raise_if_not_found=False)
            or self.env["account.account.tag"]
            for name in ("financing", "operating", "investing")
        )
        account = self.short_term_account_id.sudo()
        if not account.tag_ids & financing.union(*others):
            account.tag_ids += financing
        if not account.reconcile:
            account.reconcile = True

    def _pan_first_day(self):
        """The day of the first entry"""
        self.ensure_one()
        return max(self.entries_from or self.date, self.date)

    def _pan_first_open_day(self):
        self.ensure_one()
        lock = self.company_id._get_user_fiscal_lock_date(self.journal_id)
        return lock + timedelta(days=1) if lock.year < 9999 else lock

    def _pan_valid_moves(self):
        """The posted entries that still count: a reversed one does not."""
        return self.move_ids.filtered(
            lambda move: move.state == "posted" and not move._pan_is_reversed()
        )

    def _pan_undo(self):
        self.check_access("write")
        moves = {loan: loan.move_ids for loan in self.sudo()}
        self.sudo().with_context(pan_loan_undo=True).line_ids.move_id = False
        self.sudo().plan = False
        for loan, entries in moves.items():
            entries.with_context(pan_loan_undo=True)._pan_take_back(loan.company_id)

    def _pan_sync(self):
        """Make the entries say what the schedule says. What is posted stays; a draft that
        says something else is made again."""
        for loan in self.filtered(lambda loan: loan.state in ("running", "closed")):
            if loan.currency_id.compare_amounts(
                sum(loan.line_ids.mapped("principal")), loan.amount
            ):
                raise UserError(
                    self.env._(
                        "The principal of the schedule must be %(amount)s. It is "
                        "%(total)s.",
                        amount=loan.currency_id.format(loan.amount),
                        total=loan.currency_id.format(loan.principal_total),
                    )
                )
            if early := loan.line_ids.filtered(lambda line: line.date < loan.date):
                raise UserError(
                    self.env._(
                        "A payment on %s is before the start of the loan.",
                        format_date(self.env, early[0].date),
                    )
                )
            loan.sudo()._pan_make_entries()
            loan._pan_update_state()

    def _pan_make_entries(self):
        self.ensure_one()
        drafts = self.move_ids.filtered(lambda move: move.state == "draft")
        first_open = self._pan_first_open_day()
        lines = self.line_ids.filtered(lambda line: line.date >= self._pan_first_day())
        to_book = lines.filtered(
            lambda line: (
                not line.is_booked
                and not self.currency_id.is_zero(line.principal + line.interest)
            )
        )
        if locked := to_book.filtered(lambda line: line.date < first_open):
            raise UserError(
                self.env._(
                    "The payment of %(day)s is in a locked period. The first open day is "
                    "%(first)s.",
                    day=format_date(self.env, locked[0].date),
                    first=format_date(self.env, first_open),
                )
            )
        per_day = to_book.grouped("date")
        self._pan_plan(lines, first_open)
        moved = self._pan_reclassify(first_open)
        vals, same = [], self.env["account.move"]
        waiting = drafts.filtered(lambda move: move.auto_post == "at_date")
        waiting = {move.date: move for move in waiting}
        for day in sorted({*per_day, *moved}):
            day_lines = per_day.get(day, self.env["pan.loan.line"])
            entry = self._pan_entry_vals(day, day_lines, moved.get(day, 0))
            if (move := waiting.get(day)) and self._pan_says(move, entry, day_lines):
                same |= move
            else:
                vals.append(entry)
        others = drafts - same
        replaced = lines.filtered(lambda line: line.move_id in others)
        replaced.with_context(pan_loan_undo=True).move_id = False
        others.with_context(pan_loan_undo=True)._pan_take_back(self.company_id)
        moves = (
            self.env["account.move"]
            .with_company(self.company_id)
            .with_context(pan_loan_undo=True)
            .create(vals)
        )
        for move in moves:
            if day_lines := per_day.get(move.date):
                day_lines.with_context(pan_loan_undo=True).move_id = move
                due = move.line_ids.filtered(
                    lambda item: (
                        item.account_id == self.short_term_account_id
                        and item.balance < 0
                    )
                )
                # The payments come last, in the order of the lines of the schedule.
                due = due.sorted("id")[-len(day_lines) :]
                for line, item in zip(day_lines, due, strict=True):
                    line.with_context(pan_loan_undo=True).payment_item_id = item
        moves._post(soft=True)

    def _pan_says(self, move, vals, lines):
        """Whether a draft that waits for its day is the entry that is wanted"""
        wanted = [command[2] for command in vals["line_ids"]]
        return (
            lines.move_id == (move if lines else lines.move_id.browse())
            and all(lines.mapped("payment_item_id"))
            and move.journal_id.id == vals["journal_id"]
            and move.ref == vals["ref"]
            and [
                (item.account_id.id, item.name, item.partner_id.id, item.balance)
                for item in move.line_ids.sorted("id")
            ]
            == [
                (
                    item["account_id"],
                    item["name"],
                    item["partner_id"],
                    self.currency_id.round(item["balance"]),
                )
                for item in wanted
            ]
        )

    def _pan_plan(self, lines, first_open):
        """{day: amount} from the long-term to the short-term account: on every day, what
        is due within twelve months stands on the short-term one. What changes today was
        not known before: the days before it keep their plan, unless the schedule changed
        for an earlier day."""
        year, plan = relativedelta(months=12), self.plan or {}
        schedule = defaultdict(float)
        for line in lines:
            schedule[fields.Date.to_string(line.date)] += line.principal
        known, moved = self._pan_first_day(), {}
        if plan:
            before = plan["principal"]
            changed = [
                fields.Date.to_date(day)
                for day in {*before, *schedule}
                if self.currency_id.compare_amounts(
                    before.get(day, 0), schedule.get(day, 0)
                )
            ]
            today = fields.Date.context_today(self)
            known = max(known, first_open, min([today, *changed]))
            moved = {
                day: amount
                for day, amount in plan["moved"].items()
                if fields.Date.to_date(day) < known
            }
        total = sum(moved.values())
        days = {known, *(line.date for line in lines)}
        days |= {line.date - year for line in lines}
        for day in sorted({max(day, known) for day in days}):
            target = sum(line.principal for line in lines if line.date - year <= day)
            amount = self.currency_id.round(target - total)
            if not self.currency_id.is_zero(amount):
                moved[fields.Date.to_string(day)] = amount
                total += amount
        self.plan = {"moved": moved, "principal": dict(schedule)}

    def _pan_moved(self, moves):
        """{day: amount} that these entries moved from the long-term account"""
        result = defaultdict(float)
        for item in (moves | moves._pan_reversals()).line_ids:
            if item.account_id == self.long_term_account_id:
                result[item.date] += item.balance
        return result

    def _pan_reclassify(self, first_open):
        """{day: amount} that the books still lack of the plan. What is of a locked period
        goes on the first open day."""
        moved = defaultdict(float)
        for day, amount in self.plan["moved"].items():
            moved[max(fields.Date.to_date(day), first_open)] += amount
        for day, amount in self._pan_moved(self._pan_valid_moves()).items():
            moved[max(day, first_open)] -= amount
        return {
            day: self.currency_id.round(amount)
            for day, amount in moved.items()
            if not self.currency_id.is_zero(amount)
        }

    def _pan_entry_vals(self, day, lines, moved):
        items = []

        def add(account, balance, name):
            if not self.currency_id.is_zero(balance):
                items.append(
                    Command.create(
                        {
                            "account_id": account.id,
                            "balance": balance,
                            "name": f"{self.name} - {name}",
                            "partner_id": self.partner_id.id,
                            "currency_id": self.currency_id.id,
                            "tax_ids": [Command.clear()],
                        }
                    )
                )

        short = self.short_term_account_id
        add(self.long_term_account_id, moved, self.env._("Due within a year"))
        add(short, -moved, self.env._("Due within a year"))
        for line in lines:
            add(short, line.principal, self.env._("Principal"))
            add(self.interest_account_id, line.interest, self.env._("Interest"))
            add(short, -line.principal - line.interest, self.env._("Payment"))
        return {
            "move_type": "entry",
            "journal_id": self.journal_id.id,
            "company_id": self.company_id.id,
            "date": day,
            "ref": self.name,
            "pan_loan_id": self.id,
            "line_ids": items,
        }

    def _pan_update_state(self):
        for loan in self.filtered(lambda loan: loan.state in ("running", "closed")):
            lines = loan.line_ids.filtered(
                lambda line, loan=loan: (
                    line.date >= loan._pan_first_day()
                    and not loan.currency_id.is_zero(line.principal + line.interest)
                )
            )
            state = "closed" if all(line.is_booked for line in lines) else "running"
            if loan.state != state:
                loan.sudo().state = state

    def _pan_match(self):
        """The principal that became short against the principal that was due: what stays
        open on the short-term account is what is to be paid."""
        for loan in self:
            account = loan.short_term_account_id
            if not account.reconcile:  # switched off again by hand
                continue
            payments = loan.line_ids.payment_item_id
            items = (loan._pan_valid_moves().line_ids - payments).filtered(
                lambda item, account=account: (
                    item.account_id == account and not item.reconciled
                )
            )
            if {True, False} <= {item.balance > 0 for item in items}:
                items.reconcile()
