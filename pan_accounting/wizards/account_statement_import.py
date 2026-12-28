# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

import codecs
import hashlib
import re
import zipfile
from collections import Counter, defaultdict
from io import BytesIO
from os.path import splitext

from odoo import api, fields, models
from odoo.exceptions import UserError
from odoo.http import request
from odoo.tools import (
    config,
    escape_psql,
    format_amount,
    format_date,
    format_list,
    html2plaintext,
)
from odoo.tools.translate import get_translation

from ..models.account_bank_statement_line import MATCH_AT_ONCE
from .account_number import clean_number, is_same_account, without_currency

# What banks write when there is no reference.
NO_REFERENCE = ("", "/", "NOTPROVIDED", "NONREF")

# What Odoo needs to book one bank transaction, on a server that is busy
SECONDS_EACH = 0.03

# What a zip can hold besides statements.
NO_STATEMENT = (".pdf", ".png", ".jpg", ".jpeg", ".html", ".txt")


# The first fields of the old SWIFT format. Banks are replacing it by CAMT.053.
MT940 = re.compile(rb":20:.{0,60}?\r?\n(?:.{0,80}\r?\n)??:25:")

# These are a sheet, and need a mapping. A bank can also call a sheet .txt or .tab.
SHEETS = (".csv", ".xlsx")
MAYBE_SHEETS = (".txt", ".tab", ".tsv")

# How files start that are no statement: a PDF, pictures, a letter
NO_FILE = (
    b"%PDF",
    b"\x89PNG",
    b"\xff\xd8\xff",
    b"GIF8",
    b"RIFF",
    b"II*\0",
    b"MM\0*",
    b"{\\rtf",
)
# XML and OFX say what they are, also with a mapping on the journal
NO_SHEET = re.compile(
    rb"\s*(<|OFXHEADER|!(type|account|option|clear)\b)", re.IGNORECASE
)


def _text(value):
    return "".join((value or "").split()).upper()


def _facts(narration):
    """The numbers, dates and references in a narration: its labels are translated."""
    words = html2plaintext(narration or "").split()
    return " ".join(sorted(w for w in words if any(c.isdigit() for c in w)))


def _names(texts):
    return "; ".join(texts[:10]) + ("; ..." if len(texts) > 10 else "")


class AccountStatementImport(models.TransientModel):
    _inherit = "account.statement.import"

    pan_can_have_mapping = fields.Boolean(compute="_compute_pan_mapping")
    pan_needs_mapping = fields.Boolean(compute="_compute_pan_mapping")

    @api.depends("statement_filename")
    def _compute_pan_mapping(self):
        for wizard in self:
            kind = splitext(wizard.statement_filename or "")[1].lower()
            wizard.pan_needs_mapping = kind in SHEETS
            wizard.pan_can_have_mapping = kind in SHEETS + MAYBE_SHEETS

    @api.onchange("statement_filename")
    def _onchange_statement_filename(self):
        """The browser sends the name of an empty file without the file, and does not say
        what is wrong"""
        if self.statement_filename and not self.statement_file:
            self.statement_filename = False
            return {
                "warning": {
                    "title": self.env._("Empty file"),
                    "message": self._pan_empty(),
                }
            }
        return None

    def _pan_formats(self):
        formats = ["CAMT.053", "OFX", "QIF", "CSV", "Excel (XLSX)"]
        # Of the module for CODA, when that is installed
        if hasattr(self, "_check_coda"):
            formats.insert(0, "CODA")
        return format_list(self.env, formats, "or")

    def import_single_file(self, file_data, result):
        """A sheet does not say which bank account it is of."""
        if self.sheet_mapping_id and not self._pan_chosen_journal():
            raise UserError(
                self.env._(
                    "This file does not say which bank account it is of. Go to the "
                    "dashboard and click Import Statement on the right bank journal."
                )
            )
        res = super().import_single_file(file_data, result)
        if not result["statement_ids"] and result.get("pan_ignored"):
            raise UserError(
                self.env._(
                    "Every transaction of this file is in the books already: %s",
                    _names(result["pan_ignored"]),
                )
            )
        return res

    def _parse_file(self, data_file):
        kind = splitext(self.statement_filename or "")[1].lower()
        content = data_file.removeprefix(codecs.BOM_UTF8).strip()
        if not content.strip(b"\0"):
            raise UserError(self._pan_empty())
        if content.startswith(NO_FILE):
            raise UserError(self._pan_no_statement())
        if self.sheet_mapping_id and kind not in SHEETS and NO_SHEET.match(content):
            self.sheet_mapping_id = False
        if kind in SHEETS and not self.sheet_mapping_id:
            raise UserError(
                self.env._(
                    "Choose the mapping of this file: which column is the date, the "
                    "description and the amount."
                )
            )
        if not self.sheet_mapping_id and MT940.search(data_file):
            raise UserError(
                self.env._(
                    "This is an MT940 file. Download the statement from your bank as "
                    "CAMT.053 instead."
                )
            )
        if kind not in SHEETS and zipfile.is_zipfile(BytesIO(data_file)):
            return self._pan_parse_zip(data_file)
        try:
            found = super()._parse_file(data_file)
        except UserError as error:
            if str(error) == self._pan_oca_unknown():
                raise UserError(self._pan_no_statement()) from error
            raise
        self._pan_refuse_mixed(found if isinstance(found, list) else [found])
        return found

    def _pan_empty(self):
        return self.env._(
            "This file is empty. Download the statement from your bank again, as %s.",
            self._pan_formats(),
        )

    def _pan_no_statement(self):
        return self.env._(
            "This is not a bank statement. Download the statement from your bank as %s.",
            self._pan_formats(),
        )

    def _pan_oca_unknown(self):
        """What OCA says when no format fits. It asks a bookkeeper for a module."""
        return get_translation(
            "account_statement_import_file",
            self.env.lang or "en_US",
            "This bank statement file format is not supported.\n"
            "Did you install the Odoo module to support this format?",
            (),
        )

    def _pan_refuse_mixed(self, found):
        """One statement without an account number between others that have one: nobody
        knows of which account it is, also not when a journal was chosen."""
        filled = [one for one in found if self._check_parsed_data(one[2])]
        bare = [one for one in filled if not clean_number(one[1])]
        if bare and len(bare) < len(filled):
            raise UserError(
                self.env._(
                    "Nothing was imported: a statement in this file has no account "
                    "number, and the others have one: %s. Download it separately, and "
                    "import it from the right bank journal on the dashboard.",
                    _names(
                        [str(st.get("name") or "/") for one in bare for st in one[2]]
                    ),
                )
            )

    # Which journal ---------------------------------------------------------------

    def _pan_chosen_journal(self):
        """The journal of the card that the user started from"""
        chosen = self.env.context.get("journal_id")
        return self.env["account.journal"].browse(chosen or []).filtered("active")

    def _pan_currency(self, journal):
        # A branch can use a journal of its parent without access to that company
        return journal.currency_id or journal.sudo().company_id.currency_id

    def _pan_journals(self, account_number, currency_code):
        """The bank journals with this account number, and those of them in this currency.
        Only of the company of the chosen journal, or else of the current one."""
        Journal = self.env["account.journal"]
        code = (currency_code or "").upper()
        number = without_currency(clean_number(account_number), code)
        company = self._pan_chosen_journal().company_id or self.env.company
        journals = Journal.search(
            [
                *Journal._check_company_domain(company),
                ("type", "=", "bank"),
                ("bank_account_id", "!=", False),
            ]
        )

        def has_number(journal):
            own = clean_number(journal.sudo().bank_account_id.acc_number)
            own = without_currency(own, self._pan_currency(journal).name)
            return bool(number) and is_same_account(number, own)

        journals = journals.filtered(has_number)
        return journals, journals.filtered(
            lambda journal: self._pan_currency(journal).name.upper() == code
        )

    def _match_currency(self, currency_code):
        """OCA searches without looking at capitals, and then E_R is EUR too"""
        return super()._match_currency(escape_psql(currency_code))

    def _match_journal(self, account_number, currency):
        """A file is never placed on a guess. OCA takes the first journal of any company
        of which the number contains the one in the file, in whatever currency."""
        chosen = self._pan_chosen_journal()
        if clean_number(account_number):
            journals, right = self._pan_journals(account_number, currency.name)
        elif chosen:
            journals, right = chosen, chosen
        else:
            raise UserError(
                self.env._(
                    "This file has no bank account number. Go to the dashboard and click "
                    "Import Statement on the right bank journal."
                )
            )
        if not journals:
            raise UserError(
                self.env._(
                    "There is no bank journal with account number %(number)s in "
                    "%(company)s. Fill it in on the right bank journal, or make one.",
                    number=account_number,
                    company=(chosen.company_id or self.env.company).sudo().display_name,
                )
            )
        if chosen in right:
            right = chosen
        elif (
            chosen
            and not (chosen in journals and not right)
            and not self.env.context.get("pan_more_accounts")
        ):
            raise UserError(
                self.env._(
                    "The journal found for the file (%(found)s) is different from the "
                    "selected journal (%(chosen)s).",
                    found=", ".join((right or journals).mapped("display_name")),
                    chosen=chosen.display_name,
                )
            )
        if len(right) > 1:
            raise UserError(
                self.env._(
                    "More than one bank journal has account number %(number)s: "
                    "%(journals)s. Go to the dashboard and click Import Statement on the "
                    "right one.",
                    number=account_number,
                    journals=", ".join(right.mapped("display_name")),
                )
            )
        if not right or self._pan_currency(right) != currency:
            raise UserError(
                self.env._(
                    "This statement is in %(currency)s, and that is not the currency of "
                    "the journal: %(journals)s.",
                    currency=currency.name,
                    journals=", ".join(
                        f"{journal.display_name} ({self._pan_currency(journal).name})"
                        for journal in right or journals
                    ),
                )
            )
        return right

    def _pan_parse_zip(self, data_file):
        """Every file of a zip under its own bank account: OCA keeps only the last one.
        What is no statement is skipped by name. A statement that cannot be read still
        stops the import."""
        accounts, skipped = {}, []
        with zipfile.ZipFile(BytesIO(data_file)) as files:
            for name in files.namelist():
                if name.endswith("/"):
                    continue
                base = name.rsplit("/", 1)[-1]
                if (
                    name.startswith("__MACOSX/")
                    or base.startswith(".")
                    or base.lower().endswith(NO_STATEMENT)
                    or files.getinfo(name).file_size == 0
                ):
                    skipped.append(name)
                    continue
                try:
                    found = self._parse_file(files.read(name))
                except UserError as error:
                    raise UserError(f"{name}: {error}") from error
                for currency, account, statements in (
                    found if isinstance(found, list) else [found]
                ):
                    accounts.setdefault((currency, account), []).extend(statements)
        filled = [st for some in accounts.values() for st in some if st["transactions"]]
        if skipped and not filled:
            raise UserError(
                self.env._(
                    "There is no bank statement in this zip: %s", _names(skipped)
                )
            )
        if skipped:
            filled[0]["pan_skipped"] = skipped
        return [(*key, statements) for key, statements in accounts.items()]

    def _create_bank_statements(self, stmts_vals, result):
        """OCA's CAMT import gives its transactions no import id, so the same file twice
        was in the books twice. Give them one from what the bank wrote. The name of the
        statement is part of it, so in another statement a transaction is only ignored
        when all that the bank wrote is the same.
        A sheet has no such name, and downloads overlap, so there the day counts.
        One statement at a time: two in one zip can overlap too."""
        result["pan_count"] = result.get("pan_count", 0) + sum(
            len(st_vals["transactions"]) for st_vals in stmts_vals
        )
        most = self._pan_at_most()
        if most and result["pan_count"] > most:
            raise UserError(
                self.env._(
                    "This file has more transactions than this server can import at "
                    "once. Download the period in parts, of at most %s transactions "
                    "each.",
                    most,
                )
            )
        if later := result["pan_count"] > MATCH_AT_ONCE:
            self = self.with_context(pan_match_later=True)
        ignored, batches, skipped = [], [], []
        booked, doubtful = Counter(), defaultdict(list)
        for st_vals in stmts_vals:
            skipped += st_vals.pop("pan_skipped", [])
            batches += st_vals.pop("pan_batches", [])
            maybe, known = self._pan_already_booked(st_vals, result["statement_ids"])
            journal = self.env["account.journal"].browse(st_vals["journal_id"])
            booked[journal] += len(st_vals["transactions"]) - len(known)
            doubtful[journal] += maybe
            ignored += known
            own = {"statement_ids": [], "notifications": []}
            super(AccountStatementImport, self)._create_bank_statements([st_vals], own)
            result["statement_ids"] += own["statement_ids"]
            result["notifications"] += [
                text for text in own["notifications"] if not known
            ]
        result.setdefault("pan_ignored", []).extend(ignored)
        for text, names in (
            (self.env._("In the books already, so ignored: %s"), ignored),
            (
                self.env._(
                    "Booked as one transaction, because the bank gave no amount for each "
                    "payment in it: %s"
                ),
                batches,
            ),
            (self.env._("No bank statement, so skipped: %s"), skipped),
        ):
            if names:
                result["notifications"].append(text % _names(names))
        result["notifications"] += self._pan_tell_doubtful(booked, doubtful)
        text = self.env._(
            "These transactions are matched with invoices in the next few minutes."
        )
        if later and sum(booked.values()) and text not in result["notifications"]:
            result["notifications"].append(text)

    def _pan_at_most(self):
        """The server stops a request that takes too long, and the user gets an error
        without a reason. So say it before."""
        if not request:
            return None
        limits = [config["limit_time_real"]]
        if config["workers"]:
            limits.append(config["limit_time_cpu"])
        limits = [limit for limit in limits if limit and limit > 0]
        return int(min(limits) / SECONDS_EACH) if limits else None

    def _pan_tell_doubtful(self, booked, doubtful):
        """A period that came in before is one sentence, a few transactions are named."""
        texts, few = [], []
        for journal, names in doubtful.items():
            if len(names) < 3 or 2 * len(names) <= booked[journal]:
                few += names
                continue
            texts.append(
                self.env._(
                    "%(journal)s: %(count)s of the %(total)s transactions booked now have "
                    "the same day and amount as earlier ones: this period may have been "
                    "imported before.",
                    journal=journal.display_name,
                    count=len(names),
                    total=booked[journal],
                )
            )
        if few:
            texts.append(
                self.env._(
                    "Booked, but check these before you match them. A transaction with "
                    "the same day and amount is in the books already: %s",
                    _names(few),
                )
            )
        return texts

    def _pan_import_ids(self, st_vals, name, lines, extra):
        """The import ids that each line can have: the first one is its own, the others
        are for its equals. Two equal transactions in one statement are two: count them."""
        texts = [
            "|".join(
                str(value or "")
                for value in (
                    name,
                    line.get("date"),
                    line.get("amount"),
                    line.get("payment_ref"),
                    line.get("ref"),
                    line.get("account_number"),
                    *extra(line),
                )
            )
            for line in lines
        ]
        total, seen, ids = Counter(texts), Counter(), []
        for text in texts:
            seen[text] += 1
            order = [seen[text], *(n for n in range(1, total[text] + 1))]
            ids.append(
                [
                    f"{st_vals.get('journal_id')}-"
                    + hashlib.sha256(f"{text}|{n}".encode()).hexdigest()
                    for n in dict.fromkeys(order)
                ]
            )
        return ids

    def _pan_in_the_books(self, field, values, domain=()):
        return (
            self.env["account.bank.statement.line"]
            .sudo()
            .search([(field, "in", values), *domain], order="id")
        )

    def _pan_already_booked(self, st_vals, just_made):
        """Give every line its import id. A line that is in the books already gets the id
        of the one there, so it is ignored. Returns what looks like one in the books but is
        booked, and what is ignored, both in words. just_made: the statements of this
        import."""
        lines = st_vals["transactions"]
        name = st_vals.get("name") if not self.sheet_mapping_id else ""
        new = [line for line in lines if not line.get("unique_import_id")]
        given = {id(line) for line in lines} - {id(line) for line in new}
        # What the id was made of: now, in 19.0.1.2.0, and until 19.0.1.1.1.
        ours = zip(
            new,
            self._pan_import_ids(
                st_vals,
                name,
                new,
                lambda ln: ["2", ln.get("partner_name"), _facts(ln.get("narration"))],
            ),
            self._pan_import_ids(st_vals, name, new, lambda ln: []),
            self._pan_import_ids(st_vals, name, new, lambda ln: [ln.get("narration")]),
            strict=True,
        )
        ids = {id(line): some for line, *some in ours}
        ids.update(
            {
                id(ln): [[ln["unique_import_id"]], [], []]
                for ln in lines
                if id(ln) in given
            }
        )
        books = {
            item.unique_import_id: item
            for item in self._pan_in_the_books(
                "unique_import_id",
                [i for some in ids.values() for x in some for i in x],
            )
        }
        days = {id(line): fields.Date.to_date(line["date"]) for line in lines}
        same_day = defaultdict(list)
        for item in self._pan_in_the_books(
            "date",
            list(set(days.values())),
            [("journal_id", "=", st_vals["journal_id"])],
        ):
            same_day[item.date, round(item.amount, 2)].append(item)
        used, twins = set(), {}

        def take(line, items, test):
            twin = next((t for t in items if t.id not in used and test(line, t)), None)
            if twin:
                used.add(twin.id)
                twins[id(line)] = twin

        def by_id(line, which):
            return [books[i] for i in ids[id(line)][which] if i in books]

        for line in lines:
            take(line, by_id(line, 0)[:1], lambda ln, t: True)
        for test, which in ((self._pan_same_partner, 2), (self._pan_same_facts, 1)):
            for line in lines:
                if id(line) not in twins:
                    take(line, by_id(line, which), test)
        others = {
            id(ln): same_day[days[id(ln)], round(float(ln["amount"]), 2)]
            for ln in lines
        }
        for line in lines:
            if id(line) not in twins:
                take(
                    line,
                    others[id(line)],
                    lambda ln, t: self._pan_same(ln, t, name, id(ln) in given),
                )
        # What is left has a day and amount in common at most. One in the books is a
        # reason to doubt one in the file, first the one with the same words.
        same, twins = twins, {}
        for test in (
            self._pan_looks_like,
            lambda ln, t: t.statement_id.id not in just_made,
        ):
            for line in lines:
                if id(line) not in same and id(line) not in twins:
                    take(line, others[id(line)], test)
        doubtful, ignored = [], []
        journal = self.env["account.journal"].browse(st_vals["journal_id"])
        currency = self._pan_currency(journal)
        for line in lines:
            words = " ".join(
                str(x)
                for x in (
                    format_date(self.env, days[id(line)]),
                    format_amount(self.env, float(line["amount"]), currency),
                    line.get("partner_name"),
                    line["payment_ref"],
                )
                if x
            )
            own_id = ids[id(line)][0][0]
            if twin := same.get(id(line)):
                if not twin.unique_import_id:
                    twin.unique_import_id = own_id
                line["unique_import_id"] = twin.unique_import_id
                ignored.append(words)
                continue
            line["unique_import_id"] = own_id
            if id(line) in twins:
                doubtful.append(words)
        return doubtful, ignored

    # Is it the same transaction? When in doubt it is not: booked twice is seen when the
    # bank is matched, left out is not.

    def _pan_same_partner(self, line, twin):
        return _text(line.get("partner_name")) == _text(twin.partner_name)

    def _pan_same_facts(self, line, twin):
        return self._pan_same_partner(line, twin) and (
            _facts(line.get("narration")) == _facts(twin.narration)
        )

    def _pan_same(self, line, twin, name, given):
        """All that the bank wrote is the same, and there is a reference: many sheets have
        a word there, as iDEAL, and an end-to-end id is what the payer made of it."""
        ref = _text(line.get("ref"))
        own_id = f"{twin.journal_id.id}-"
        other_bank_id = twin.unique_import_id and not (
            twin.unique_import_id.startswith(own_id)
            and len(twin.unique_import_id) == len(own_id) + 64
        )
        if given and other_bank_id:
            return False  # the bank gave each its own id
        return (
            ref == _text(twin.ref)
            and (ref not in NO_REFERENCE or (name and twin.statement_id.name == name))
            and _text(twin.payment_ref) == _text(line["payment_ref"])
            and _text(line.get("account_number")) == _text(twin.account_number)
            and self._pan_same_facts(line, twin)
        )

    def _pan_looks_like(self, line, twin):
        ref = _text(line.get("ref"))
        return _text(twin.payment_ref) == _text(line["payment_ref"]) or (
            ref not in NO_REFERENCE and ref == _text(twin.ref)
        )

    def import_file_and_reconcile_button(self):
        """From the menu there is no journal to open: show the transactions of this file."""
        action = super().import_file_and_reconcile_button()
        if self.env.context.get("journal_id"):
            return action
        target = self.env["ir.actions.actions"]._for_xml_id(
            "pan_accounting.action_bank_transactions"
        )
        if action.get("tag") == "display_notification":
            action["params"]["next"] = target
            return action
        return target
