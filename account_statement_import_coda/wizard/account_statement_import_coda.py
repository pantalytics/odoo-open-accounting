# Copyright 2015-2017 ACSONE SA/NV (<http://acsone.eu>)
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl.html).

import datetime
import logging
import re

from dateutil import parser as date_parser
from markupsafe import escape

from odoo import api, models
from odoo.exceptions import UserError

from .coda_parser import (
    AmountSign,
    CodaParser,
    CodaParserException,
    DamagedFile,
    MovementRecordType,
)

_logger = logging.getLogger(__name__)

if CodaParserException is None:
    _logger.error(
        "CODA parser unavailable because the `pycoda` Python library cannot "
        "be found. It can be downloaded and installed from "
        "`https://pypi.python.org/pypi/pycoda`."
    )


def clean_number(value):
    """Without spaces and punctuation; what is only that is no number"""
    number = re.sub(r"[\W_]+", "", value or "").upper()
    return "" if number == "NOTPROVIDED" else number


def with_iban(number):
    """The number, and its IBAN when it is a Belgian number with a right check number"""
    if re.fullmatch("[0-9]{12}", number):
        if (int(number[:10]) % 97 or 97) == int(number[10:]):
            return {number, f"BE{98 - int(number + '111400') % 97:02}{number}"}
    return {number}


class AccountStatementImport(models.TransientModel):
    _inherit = "account.statement.import"

    def _check_coda(self, data_file):
        if CodaParserException is None:
            return False
        # Matches the first 24 characters of a CODA file, as defined by
        # the febelfin specifications
        return (
            re.match(rb"(\xef\xbb\xbf)?\s*0{5}\d{9}05[ D] {7}", data_file) is not None
        )

    def _get_coda_journals(self, acc_number):
        """The bank journals with exactly this account number, of one company"""
        Journal = self.env["account.journal"]
        chosen = Journal.browse(self.env.context.get("journal_id") or [])
        numbers = with_iban(clean_number(acc_number)) - {""}
        journals = Journal.search(
            [
                *Journal._check_company_domain(chosen.company_id or self.env.company),
                ("type", "=", "bank"),
                ("bank_account_id", "!=", False),
            ]
        )
        return journals.filtered(
            lambda j: clean_number(j.sudo().bank_account_id.acc_number) in numbers
        )

    def _get_acc_number(self, acc_number):
        # fix for Triodos Bank coda file
        # A Belgian number without IBAN: return the number of the journal
        accounts = self._get_coda_journals(acc_number).sudo().bank_account_id
        return accounts.acc_number if len(accounts) == 1 else acc_number

    def import_single_statement(self, single_statement_data, result):
        is_coda = [vals.pop("coda", False) for vals in single_statement_data[2]]
        if any(is_coda):
            self = self.with_context(coda_statement=True)
        return super(AccountStatementImport, self).import_single_statement(
            single_statement_data, result
        )

    def _match_journal(self, account_number, currency):
        """Odoo takes the first journal of which the number contains the one in the file.
        A CODA statement never goes to a journal on a guess."""
        if not self.env.context.get("coda_statement"):
            return super()._match_journal(account_number, currency)
        chosen = self.env["account.journal"].browse(
            self.env.context.get("journal_id") or []
        )
        chosen = chosen.filtered("active")
        number = clean_number(account_number)
        if not number and not chosen:
            raise UserError(
                self.env._(
                    "This file has no bank account number. Go to the dashboard and "
                    "click Import Statement on the right bank journal."
                )
            )
        found = self._get_coda_journals(account_number) if number else chosen
        right = found.filtered(
            lambda j: (j.currency_id or j.sudo().company_id.currency_id) == currency
        )
        if chosen in right:
            return chosen
        if len(right) == 1 and not chosen:
            return right
        if right:
            raise UserError(
                self.env._(
                    "Account number %(number)s is that of: %(journals)s. Go to the "
                    "dashboard and click Import Statement on the right bank journal.",
                    number=account_number,
                    journals=", ".join(right.mapped("display_name")),
                )
            )
        if found:
            raise UserError(
                self.env._(
                    "This statement is in %(currency)s, and that is not the currency of "
                    "the journal: %(journals)s.",
                    currency=currency.name,
                    journals=", ".join(found.mapped("display_name")),
                )
            )
        raise UserError(
            self.env._(
                "There is no bank journal with account number %(number)s in "
                "%(company)s. Fill it in on the right bank journal, or make one.",
                number=account_number,
                company=(chosen.company_id or self.env.company).sudo().display_name,
            )
        )

    def _refuse_mixed(self, found):
        """Nobody knows of which account one statement without a number is, when the
        others in the file have one"""
        filled = [one for one in found if self._check_parsed_data(one[2])]
        bare = [one for one in filled if not clean_number(one[1])]
        if bare and len(bare) < len(filled):
            raise UserError(
                self.env._(
                    "Nothing was imported: a statement in this file has no account "
                    "number, and the others have one: %s. Download it separately, and "
                    "import it from the right bank journal on the dashboard.",
                    ", ".join(str(st.get("name")) for one in bare for st in one[2]),
                )
            )

    @api.model
    def _parse_file(self, data_file):
        if not self._check_coda(data_file):
            return super()._parse_file(data_file)
        accounts = {}
        try:
            for statement in CodaParser().parse(data_file):
                accounts.setdefault(
                    (statement.currency, statement.acc_number), []
                ).append(self.get_st_vals(statement))
        except UserError:
            raise
        except DamagedFile as e:
            raise UserError(
                self.env._(
                    "This file is damaged or incomplete. Download it again from "
                    "your bank."
                )
            ) from e
        except Exception as e:
            _logger.info("Error when parsing coda file", exc_info=True)
            raise UserError(
                self.env._(
                    "The following problem occurred during import. "
                    "The file might not be valid.\n\n %s",
                    e.msg if isinstance(e, CodaParserException) else e,
                )
            ) from e
        found = [
            (currency, self._get_acc_number(acc_number), vals)
            for (currency, acc_number), vals in accounts.items()
        ]
        self._refuse_mixed(found)
        return found

    def get_st_vals(self, statement):
        """
        This method return a dict of vals that can be passed to
        create method of statement.
        :return: dict of vals that represent additional infos for the statement
            found in the file.
            {
             'name': paper_seq_number
             'balance_start': balance_start,
             'balance_end_real': balance_end_real,
             'transactions': transactions
            }
        """
        balance_start = statement.old_balance
        if statement.old_balance_amount_sign == AmountSign.DEBIT:
            balance_start = -balance_start
        balance_end_real = statement.new_balance
        if statement.new_balance_amount_sign == AmountSign.DEBIT:
            balance_end_real = -balance_end_real
        transactions = []
        statement_date = statement.new_balance_date
        vals = {
            "balance_start": balance_start,
            "balance_end_real": balance_end_real,
            "date": statement_date,
            "transactions": transactions,
            "coda": True,
        }
        # A bank without statements on paper leaves zeros
        name = next(
            (
                number
                for number in (statement.paper_seq_number, statement.coda_seq_number)
                if number and number.strip("0")
            ),
            statement_date,
        )
        if name:
            year = ""
            if statement_date and name != statement_date:
                parsed_date = date_parser.parse(statement_date)
                year = f"{parsed_date.year}/"
            vals.update({"name": f"{year}{name}"})

        globalisation_dict = {
            st.ref_move: st
            for st in statement.movements
            if st.type == MovementRecordType.GLOBALISATION
        }
        # The information records of a movement come right after it. Those of a total that
        # is not booked itself are for each of its details.
        information_dict = {}
        for movement in statement.movements:
            infos = information_dict.setdefault(movement, [])
            if (
                movement.parent
                and movement.parent.type == MovementRecordType.GLOBALISATION
            ):
                infos += information_dict[movement.parent]
            infos += movement.informations

        for sequence, line in enumerate(
            filter(
                lambda s: s.type != MovementRecordType.GLOBALISATION,
                statement.movements,
            )
        ):
            info = self.get_st_line_vals(line, globalisation_dict, information_dict)
            info["sequence"] = sequence
            info["unique_import_id"] = (
                statement.coda_seq_number
                + "-"
                + statement.old_balance_date
                + "-"
                + statement.new_balance_date
                + "-"
                + info["unique_import_id"]
            )
            transactions.append(info)
        return vals

    def get_st_line_note(self, line, information_dict):
        """This method returns a formatted note from line information"""
        note = []
        if line.counterparty_name:
            note.append(self.env._("Counter Party") + ": " + line.counterparty_name)
        if line.counterparty_number:
            note.append(
                self.env._("Counter Party Account") + ": " + line.counterparty_number
            )
        if line.counterparty_address:
            note.append(
                self.env._("Counter Party Address") + ": " + line.counterparty_address
            )
        infos = information_dict.get(line, [])
        if line.communication or infos:
            communications = []
            if line.communication:
                communications.append(line.communication)
            for info in infos:
                communications.append(info.communication)
            note.append(self.env._("Communication") + ": " + " ".join(communications))
        # Details that do not add up to the line are not booked, so tell them here
        for detail in line.details:
            note.append(self.get_st_line_note(detail, information_dict))
        return "\n".join(filter(None, note)) or None

    def get_st_line_label(self, line):
        """What the counterparty wrote, or else what says most about the line"""
        while line:
            free = [i.communication for i in line.informations if not i.is_structured]
            label = (
                line.communication
                or " ".join(free).strip()
                or line.payment_reference
                or line.counterparty_name
            )
            if label:
                return label
            line = line.parent
        return None

    def get_st_line_vals(self, line, globalisation_dict, information_dict):
        """
        This method must return a dict of vals that can be passed to create
        method of statement line in order to record it. It is the
        responsibility of every parser to give this dict of vals,
        so each one can implement his own way of recording the lines.
            :param:  line: a dict of vals that represent a line of
            result_row_list
            :return: dict of values to give to the create method of
            statement line,
                     it MUST contain at least:
                {
                    'date':value,
                    'amount':value,
                    'payment_ref':value,
                }
        """
        amount = line.transaction_amount
        if line.transaction_amount_sign == AmountSign.DEBIT:
            amount = -amount
        note = self.get_st_line_note(line, information_dict)
        return {
            "date": line.entry_date or datetime.datetime.now().date(),
            "amount": amount,
            "payment_ref": self.get_st_line_label(line) or line.ref,
            "ref": line.ref,
            "partner_name": line.counterparty_name or None,
            "account_number": line.counterparty_number or None,
            # The field is HTML, the bank's text is not
            "narration": note and str(escape(note)),
            "unique_import_id": line.ref
            + "-"
            + line.transaction_ref
            + "-"
            + line.transaction_date,
        }
