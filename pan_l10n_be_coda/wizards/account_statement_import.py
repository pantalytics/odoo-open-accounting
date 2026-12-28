# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

import zipfile
from io import BytesIO

from odoo import models
from odoo.exceptions import UserError
from odoo.tools import float_compare
from odoo.tools.misc import formatLang

from odoo.addons.account_statement_import_coda.wizard.coda_parser import records
from odoo.addons.pan_accounting.wizards.account_number import clean_number


class AccountStatementImport(models.TransientModel):
    _inherit = "account.statement.import"

    def import_single_file(self, file_data, result):
        """A journal can have a mapping for its sheets. This is no sheet."""
        if self.sheet_mapping_id and self._check_coda(file_data):
            self.sheet_mapping_id = False
        if self._pan_has_more_accounts(file_data):
            # Each of them says itself which journal it is for
            self = self.with_context(pan_more_accounts=True)
        res = super(AccountStatementImport, self).import_single_file(file_data, result)
        if unknown := result.pop("pan_unknown_accounts", None):
            if not result["statement_ids"] and not result.get("pan_ignored"):
                # Nothing is left of the file: only say why, this never imports
                for currency, account, statements in unknown:
                    if self._check_parsed_data(statements):
                        self._match_journal(account, self._match_currency(currency))
            result["notifications"].append(
                self.env._(
                    "No bank journal with this account, so skipped: %s",
                    ", ".join(
                        dict.fromkeys(
                            f"{account} {currency}"
                            for currency, account, _st in unknown
                        )
                    ),
                )
            )
        if (
            not result["statement_ids"]
            and not result.get("pan_ignored")
            and self._check_coda(file_data)
        ):
            raise UserError(self.env._("There are no transactions in this file."))
        # The last record says whether another statement comes after it
        if self._check_coda(file_data) and records(file_data)[-1][127] == "1":
            result["notifications"].append(
                self.env._(
                    "This file says that more statements follow, and they are not in it. "
                    "Compare the last balance with your bank."
                )
            )
        return res

    def import_single_statement(self, single_statement_data, result):
        """A bank puts all accounts of a company in one CODA file, also those that are
        not in these books"""
        currency, account, statements = single_statement_data
        # CAMT and the others stay as they are, and so does a file without an account
        is_coda = [vals.pop("coda", False) for vals in statements]
        if any(is_coda) and currency and clean_number(account):
            if not self._pan_journals(account, currency)[1]:
                result.setdefault("pan_unknown_accounts", []).append(
                    single_statement_data
                )
                return False
        return super().import_single_statement(single_statement_data, result)

    def _pan_has_more_accounts(self, file_data):
        """A CODA file of the chosen journal and of other accounts too"""
        chosen = self._pan_chosen_journal()
        if not chosen or not (
            self._check_coda(file_data) or zipfile.is_zipfile(BytesIO(file_data))
        ):
            return False
        found = self.with_context(active_id=self.id)._parse_file(file_data)
        found = found if isinstance(found, list) else [found]
        return (
            len(found) > 1
            and all(vals.get("coda") for one in found for vals in one[2])
            and all(clean_number(one[1]) for one in found)
            and any(chosen in self._pan_journals(one[1], one[0])[1] for one in found)
        )

    def _pan_parse_zip(self, data_file):
        """Banks call a CODA file .txt too, and in a zip that is no statement"""
        with zipfile.ZipFile(BytesIO(data_file)) as files:
            named_txt = {
                name
                for name in files.namelist()
                if name.lower().endswith(".txt") and self._check_coda(files.read(name))
            }
            if named_txt:
                renamed = BytesIO()
                with zipfile.ZipFile(renamed, "w") as new:
                    for name in files.namelist():
                        end = ".coda" if name in named_txt else ""
                        new.writestr(name + end, files.read(name))
                data_file = renamed.getvalue()
        return super()._pan_parse_zip(data_file)

    def get_st_vals(self, statement):
        """Refuse a statement that does not add up, as with CAMT"""
        vals = super().get_st_vals(statement)
        moved = sum(line["amount"] for line in vals["transactions"])
        start, end = vals["balance_start"], vals["balance_end_real"]
        if end is not None and float_compare(start + moved, end, 2):
            raise UserError(
                self.env._(
                    "Statement %(name)s does not add up, so nothing was imported: it "
                    "opens at %(start)s, its transactions add up to %(moved)s and it "
                    "closes at %(end)s. Download it again from your bank.",
                    name=vals.get("name") or "",
                    start=formatLang(self.env, start),
                    moved=formatLang(self.env, moved),
                    end=formatLang(self.env, end),
                )
            )
        vals["pan_batches"] = [
            self.env._(
                "%(date)s %(amount)s (%(count)s payments)",
                date=line["date"],
                amount=line["amount"],
                count=count,
            )
            for line in vals["transactions"]
            if (count := line.pop("pan_batch", 0))
        ]
        for line in vals["transactions"]:
            # It has the place in the file in it, so in another file it is another one
            line.pop("unique_import_id")
        return vals

    def get_st_line_vals(self, line, *args):
        """The bank's own reference, and not where in the file the transaction was. With
        that, a transaction that is in two files is recognized as in any bank file."""
        vals = super().get_st_line_vals(line, *args)
        reference = line.transaction_ref
        vals["ref"] = reference if reference.strip("0 ") else False
        if len(line.details) > 1:
            vals["pan_batch"] = len(line.details)
        return vals
