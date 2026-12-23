# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import models
from odoo.exceptions import UserError
from odoo.tools import float_compare
from odoo.tools.misc import formatLang

NOT_BOOKED = ("PDNG", "INFO")


class CamtParser(models.AbstractModel):
    _inherit = "account.statement.import.camt.parser"

    def parse_entry(self, ns, node):
        """The transactions of an entry add up to that entry. OCA gives a transaction
        without an amount of its own the amount of the whole entry, and takes the amount
        the other bank sent, before costs or in its own currency."""
        if "".join(node.xpath("ns:Sts//text()", namespaces={"ns": ns})).strip() in (
            NOT_BOOKED
        ):
            return
        lines = list(super().parse_entry(ns, node))
        amount = self.parse_amount(ns, node)
        if amount and float_compare(sum(ln["amount"] for ln in lines), amount, 2):
            lines = [self._pan_one_line(lines, amount)]
        yield from lines

    def _pan_one_line(self, lines, amount):
        """The bank moved one amount: book that, with what all the details say alike."""
        line = {**lines[0], "amount": amount}
        if len(lines) > 1:
            line["pan_batch"] = len(lines)
            for key in ("partner_name", "account_number", "ref"):
                if len({ln.get(key) for ln in lines}) > 1:
                    line.pop(key, None)
            texts = dict.fromkeys(ln["payment_ref"] for ln in lines)
            texts.pop("/", None)
            line["payment_ref"] = ", ".join(list(texts)[:5]) or "/"
            line["narration"] = "\n\n".join(ln["narration"] for ln in lines)
        return line

    def parse_statement(self, ns, node):
        """Remember the account of each statement, and refuse one that does not add up."""
        result = super().parse_statement(ns, node)
        result["pan_account"] = (result.get("currency"), result.get("account_number"))
        result["pan_batches"] = [
            self.env._(
                "%(date)s %(amount)s (%(count)s payments)",
                date=line.get("date"),
                amount=line["amount"],
                count=count,
            )
            for line in result["transactions"]
            if (count := line.pop("pan_batch", 0))
        ]
        codes = set(
            node.xpath("ns:Bal/ns:Tp/ns:CdOrPrtry/ns:Cd/text()", namespaces={"ns": ns})
        )
        start, end = result["balance_start"], result["balance_end_real"]
        moved = sum(line["amount"] for line in result["transactions"])
        if (
            result["transactions"]
            and codes & {"OPBD", "PRCD"}
            and "CLBD" in codes
            and float_compare(start + moved, end, 2)
        ):
            raise UserError(
                self.env._(
                    "Statement %(name)s does not add up, so nothing was imported: it "
                    "opens at %(start)s, its transactions add up to %(moved)s and it "
                    "closes at %(end)s. Download it again from your bank.",
                    name=result.get("name") or "",
                    start=formatLang(self.env, start),
                    moved=formatLang(self.env, moved),
                    end=formatLang(self.env, end),
                )
            )
        return result

    def parse(self, data):
        """A file can hold several bank accounts. OCA books all of it on the last one."""
        currency, account, statements = super().parse(data)
        accounts = {}
        for statement in statements:
            accounts.setdefault(statement.pop("pan_account"), []).append(statement)
        if len(accounts) < 2:
            return currency, account, statements
        return [(*key, some) for key, some in accounts.items()]
