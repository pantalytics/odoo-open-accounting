# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).
"""Close a return: keep the amounts, link the entries, empty the VAT accounts (411, 451)
into the VAT current account (4112, 4512) and lock the period. And back again."""

from collections import defaultdict

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.fields import Command, Domain
from odoo.tools import SQL
from odoo.tools.misc import format_date

from . import grids


class VatReturn(models.Model):
    _inherit = "pan.l10n.be.vat.return"

    closing_move_id = fields.Many2one(
        "account.move",
        string="Closing Entry",
        readonly=True,
        copy=False,
        ondelete="restrict",
    )
    # Its items on 4112 and 4512, whatever accounts the tax groups have later
    current_item_ids = fields.Many2many(
        "account.move.line", readonly=True, copy=False, string="VAT Current Account"
    )
    # Closing entries in a hashed journal, with their reversals
    taken_back_ids = fields.Many2many(
        "account.move",
        "pan_l10n_be_vat_return_taken_back_rel",
        readonly=True,
        copy=False,
        string="Reversed Closing Entries",
    )
    # Entries of this return changed after it was closed, and somebody closed that later
    # return knowing it: the grids as they were then
    # [[id of that later return, {grid: amount}], ...]
    changes_seen = fields.Json(readonly=True, copy=False)
    lock_date_before = fields.Date(readonly=True, copy=False)

    # Which items -------------------------------------------------------------

    def _vat_items_domain(self):
        """What is on a VAT account: the tax of a Belgian tax, or an item that somebody
        gave a grid of frame IV or V by hand."""
        tax = Domain("tax_line_id.country_id.code", "=", "BE") & Domain(
            "tax_repartition_line_id.use_in_tax_closing", "=", True
        )
        names = [tag for tag, grid in grids.TAGS.items() if grid.code in grids.TAX]
        by_hand = (
            Domain("tax_line_id", "=", False)
            & Domain("tax_tag_ids", "in", list(self._tags(names)))
            & Domain("account_id.internal_group", "not in", ("income", "expense"))
        )
        # The VAT of other countries for the One Stop Shop return, on the same accounts
        oss = self.env.ref("l10n_eu_oss.tag_oss", raise_if_not_found=False)
        if oss:
            tax &= Domain("tax_tag_ids", "not in", oss.ids)
        return tax | by_hand

    def _closing_balances(self):
        """{(account, tax group): what is on it for this return and was not closed}"""
        found = defaultdict(float)
        Line = self.env["account.move.line"].sudo()
        for account, group, balance in Line._read_group(
            self._entries_domain() & self._vat_items_domain(),
            ["account_id", "tax_group_id"],
            ["balance:sum"],
        ):
            found[account, group] += balance
        return found

    def _closing_values(self):
        """([values of an item] on the VAT accounts, [the same] on the VAT current
        account) of the closing entry, less what earlier versions of this return booked"""
        self.ensure_one()
        currency = self.currency_id
        per_account = defaultdict(float)
        for (account, _group), balance in self._closing_balances().items():
            per_account[account] -= balance
        current = defaultdict(float)
        if not currency.is_zero(self.balance):
            current[self._current_account(self.balance)] = -self.balance
        for before in (self._chain() - self).sudo():
            for line in before.closing_move_id.line_ids - before.current_item_ids:
                per_account[line.account_id] -= line.balance
            for line in before.current_item_ids:
                current[line.account_id] -= line.balance
        return tuple(
            [
                {
                    "account_id": account.id,
                    "name": self.env._("VAT return %s", self.name),
                    "balance": currency.round(balance),
                }
                for account, balance in sorted(
                    balances.items(), key=lambda item: item[0].code or ""
                )
                if not currency.is_zero(balance)
            ]
            for balances in (per_account, current)
        )

    def _tax_groups(self):
        return (
            self.env["account.tax.group"]
            .sudo()
            .search(
                [
                    ("company_id", "parent_of", self.company_id.id),
                    ("country_id.code", "=", "BE"),
                ]
            )
        )

    def _current_account(self, due):
        """4512 when there is something to pay, 4112 when there is something to get"""
        field = "tax_payable_account_id" if due > 0 else "tax_receivable_account_id"
        account = self._tax_groups()[field][:1]
        if not account:
            raise UserError(
                self.env._(
                    "Set the Tax Payable Account and the Tax Receivable Account on the "
                    "tax groups of Belgium."
                )
            )
        return account

    def _closing_difference(self):
        """The VAT accounts less the grids: not zero when an entry has only one of both"""
        self.ensure_one()
        accounts = -sum(self._closing_balances().values())
        return self.currency_id.round(accounts - self.balance)

    # Close -------------------------------------------------------------------

    def action_close(self):
        """Asks first when something is open"""
        self.ensure_one()
        self._check_can_close()
        if self.warnings:
            wizard = self.env["pan.l10n.be.vat.confirm"].create({"return_id": self.id})
            return {
                "type": "ir.actions.act_window",
                "name": self.env._("Before You Close"),
                "res_model": wizard._name,
                "res_id": wizard.id,
                "view_mode": "form",
                "target": "new",
            }
        self._close()
        return True

    def _wait_for_others(self):
        """Somebody else can be closing it. When that is done the database refuses this
        one, Odoo starts it again, and it sees the new state."""
        self.flush_recordset()
        self.env.cr.execute(
            SQL(
                "UPDATE %s SET write_date = write_date WHERE id IN %s",
                SQL.identifier(self._table),
                tuple(self.ids),
            )
        )
        self.invalidate_recordset()

    def _check_can_close(self):
        self.check_access("write")
        self._wait_for_others()
        if self.state != "draft":
            raise UserError(self.env._("Return %s is closed.", self.name))
        if self._is_stale():
            raise UserError(self.env._("Entries changed. Press Update."))
        if self.blocking:
            raise UserError(self.blocking)

    def _close(self):
        """Everything or nothing"""
        self._check_can_close()
        record = self.sudo()
        record.open_when_closed = self.warnings
        vat_accounts, current_account = record._closing_values()
        if vat_accounts or current_account:
            journal = record._closing_journal()
            move = (
                self.env["account.move"]
                .sudo()
                .with_company(self.company_id)
                .create(
                    {
                        "move_type": "entry",
                        "company_id": self.company_id.id,
                        "journal_id": journal.id,
                        "date": self.date_to,
                        "ref": self.env._("VAT return %s", self.name),
                        "line_ids": [
                            Command.create({**item, "sequence": number})
                            for number, item in enumerate(
                                vat_accounts + current_account
                            )
                        ],
                    }
                )
            )
            move._post(soft=False)
            record.closing_move_id = move
            record.current_item_ids = move.line_ids.sorted("sequence")[
                len(vat_accounts) :
            ]
        record._link_entries()
        record._changes_are_seen()
        record.replaces_id._let_nobody_correct()
        company = record.company_id
        record.lock_date_before = company.tax_lock_date
        if not company.tax_lock_date or company.tax_lock_date < self.date_to:
            company.tax_lock_date = self.date_to
        record.write({"state": "closed", "closed_on": fields.Datetime.now()})
        record._make_xml()

    def _changes_are_seen(self):
        """The person was told, and books the difference on this return or not: the
        next returns do not ask for it again"""
        earlier = self._other_returns().filtered(lambda r: r.date_to < self.date_from)
        changed, books, _differences = earlier._changed_after_closing(unseen=True)
        for vat_return in changed:
            seen = vat_return.sudo().changes_seen or []
            vat_return.sudo().changes_seen = [*seen, [self.id, books[vat_return.id]]]

    def _closing_journal(self):
        journal = (
            self.env["account.journal"]
            .sudo()
            .search(
                [
                    *self.env["account.journal"]._check_company_domain(self.company_id),
                    ("type", "=", "general"),
                ],
                limit=1,
            )
        )
        if not journal:
            raise UserError(
                self.env._(
                    "%s has no journal of the type Miscellaneous.",
                    self.company_id.display_name,
                )
            )
        return journal

    # And back ----------------------------------------------------------------

    def action_draft(self):
        self.ensure_one()
        self.check_access("write")
        self._wait_for_others()
        if self.state != "closed":
            raise UserError(
                self.env._("Only a closed return that is not filed goes back to draft.")
            )
        later = self._closed_later()
        if later:
            raise UserError(self.env._("Return %s is closed already.", later.name))
        record = self.sudo()
        record._take_back_closing_move()
        company = record.company_id
        if company.tax_lock_date == record.date_to:
            company.tax_lock_date = record.lock_date_before
        record._unlink_entries()
        for other in self._other_returns().sudo().filtered("changes_seen"):
            seen = [one for one in other.changes_seen if one[0] != self.id]
            if len(seen) < len(other.changes_seen):
                other.changes_seen = seen
        record.write({"state": "draft", "closed_on": False, "filed_on": False})
        record.open_when_closed = False
        record._remove_xml()
        if record.replaces_id:
            record.replaces_id._let_correct()
        self.action_update()
        return True

    def _closed_later(self):
        return self.search(
            [
                ("company_id", "=", self.company_id.id),
                ("state", "!=", "draft"),
                ("date_from", ">", self.date_to),
            ],
            order="date_from",
            limit=1,
        )

    def _take_back_closing_move(self):
        move = self.closing_move_id
        if move.line_ids.matched_debit_ids or move.line_ids.matched_credit_ids:
            raise UserError(
                self.env._(
                    "Closing entry %s is matched with a payment. Unreconcile it first.",
                    move.name,
                )
            )
        # First off the return, which keeps its closing entry as it is
        self.write({"closing_move_id": False, "current_item_ids": [Command.clear()]})
        if not move:
            return
        if move.inalterable_hash:
            self.taken_back_ids |= move | move._reverse_moves(
                [{"date": move.date, "ref": self.env._("Reversal of %s", move.name)}],
                cancel=True,
            )
        else:
            move.button_draft()
            move.button_cancel()

    # File and correct --------------------------------------------------------

    def action_file(self):
        self.ensure_one()
        self.check_access("write")
        self._wait_for_others()
        if self.state != "closed":
            raise UserError(self.env._("Close the return first."))
        self.sudo().write(
            {
                "state": "filed",
                "filed_on": self.filed_on or fields.Date.context_today(self),
            }
        )
        return True

    def action_not_filed(self):
        """Marked by mistake, or Intervat did not take it"""
        self.ensure_one()
        self.check_access("write")
        self._wait_for_others()
        if self.state != "filed" or self.replaced_by_ids:
            raise UserError(self.env._("Only the last filed return can be set back."))
        if self.intervat_reference:
            raise UserError(
                self.env._("Intervat has this return: %s.", self.intervat_reference)
            )
        self.sudo().write({"state": "closed", "filed_on": False})
        return True

    def action_correct(self):
        """A new return for the same period, open to whoever makes it"""
        self.ensure_one()
        self.check_access("write")
        self._wait_for_others()
        if self.state != "filed":
            raise UserError(self.env._("Only a filed return can be corrected."))
        if self.replaced_by_ids:
            return self.replaced_by_ids[:1]._open()
        if self._past_deadline():
            raise UserError(self._too_late())
        correction = self.sudo().create(
            {
                "company_id": self.company_id.id,
                "year": self.year,
                "period": self.period,
                "replaces_id": self.id,
                "client_listing_nihil": self.client_listing_nihil,
                "ask_restitution": self.ask_restitution,
                "ask_payment": self.ask_payment,
            }
        )
        self._let_correct()
        return correction.sudo(False)._open()

    @api.depends("state", "deadline", "replaced_by_ids")
    def _compute_can_correct(self):
        for record in self:
            record.can_correct = (
                record.state == "filed"
                and not record.replaced_by_ids
                and not record._past_deadline()
            )

    def _past_deadline(self):
        return self.deadline < fields.Date.context_today(self)

    def _too_late(self):
        return self.env._(
            "A return can be replaced until its deadline, %s. After that, corrections "
            "go on the next return.",
            format_date(self.env, self.deadline),
        )

    def _let_correct(self):
        """Whoever corrects this return may change entries of its period meanwhile"""
        self._let_nobody_correct()
        # The lock date of a company holds for its branches too
        locked = self.company_id.sudo().parent_ids.filtered(
            lambda c: c.tax_lock_date and c.tax_lock_date >= self.date_from
        )
        self.env["account.lock_exception"].sudo().create(
            [
                {
                    "company_id": company.id,
                    "user_id": self.env.uid,
                    "tax_lock_date": fields.Date.subtract(self.date_from, days=1),
                    "end_datetime": fields.Datetime.to_datetime(
                        fields.Date.add(self.deadline, days=1)
                    ),
                    "reason": self.env._("Correction of VAT return %s", self.name),
                    "pan_be_vat_return_id": self.id,
                }
                for company in locked
            ]
        )

    def _let_nobody_correct(self):
        """Odoo makes the exceptions of a company again when a lock date changes, so they
        are looked up"""
        self.env["account.lock_exception"].sudo().search(
            [("pan_be_vat_return_id", "in", self.ids)]
        ).action_revoke()

    def _open(self):
        return {
            "type": "ir.actions.act_window",
            "res_model": self._name,
            "res_id": self.id,
            "views": [[False, "form"]],
        }

    def action_open_closing_move(self):
        self.ensure_one()
        return {
            "type": "ir.actions.act_window",
            "res_model": "account.move",
            "res_id": self.closing_move_id.id,
            "views": [[False, "form"]],
        }

    def action_open_replacement(self):
        self.ensure_one()
        return self.replaced_by_ids[:1]._open()

    def unlink(self):
        """A correction that nobody makes closes the period again"""
        corrected = self.replaces_id
        res = super().unlink()
        corrected._let_nobody_correct()
        return res
