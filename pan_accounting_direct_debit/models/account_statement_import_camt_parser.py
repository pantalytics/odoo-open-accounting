# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

from odoo import models

NOT_GIVEN = ("NOTPROVIDED", "NONREF")
OURS = ("pan_end_to_end", "pan_return_code", "pan_return_charges")


class CamtParser(models.AbstractModel):
    _inherit = "account.statement.import.camt.parser"

    def parse_entry(self, ns, node):
        """Which file a batch is of. Banks say so on the batch or on what is in it."""
        found = node.xpath(
            "ns:NtryDtls/ns:Btch/ns:PmtInfId/text()|ns:NtryDtls/ns:Btch/ns:MsgId/text()|"
            "ns:NtryDtls/ns:TxDtls/ns:Refs/ns:PmtInfId/text()|"
            "ns:NtryDtls/ns:TxDtls/ns:Refs/ns:MsgId/text()",
            namespaces={"ns": ns},
        )
        names = dict.fromkeys(some.strip() for some in found)
        batch = " ".join(name for name in names if name not in NOT_GIVEN)
        for line in super().parse_entry(ns, node):
            if batch and len(names) <= 4:
                line["pan_file_reference"] = batch
            yield line

    def parse_transaction_details(self, ns, node, transaction):
        """What the bank says about a returned collection, as data. OCA has it in the
        notes only, behind a label in the language of the user."""
        result = super().parse_transaction_details(ns, node, transaction)

        def text(path):
            found = node.xpath(f"{path}/text()", namespaces={"ns": ns})
            return next((some.strip() for some in found if some.strip()), False)

        reference = text("ns:Refs/ns:EndToEndId")
        if reference and reference not in NOT_GIVEN:
            transaction["pan_end_to_end"] = reference[:35]
        code = text("ns:RtrInf/ns:Rsn/ns:Cd") or text("ns:RtrInf/ns:Rsn/ns:Prtry")
        if code:
            transaction["pan_return_code"] = code
            charges = node.xpath(
                "ns:Chrgs/ns:TtlChrgsAndTaxAmt|ns:Chrgs/ns:Amt|ns:Chrgs/ns:Rcrd/ns:Amt",
                namespaces={"ns": ns},
            )
            total = [some for some in charges if some.tag.endswith("TtlChrgsAndTaxAmt")]
            transaction["pan_return_charges"] = sum(
                float(some.text) for some in total or charges
            )
        return result

    def _pan_one_line(self, lines, amount):
        line = super()._pan_one_line(lines, amount)
        for key in OURS:
            if len({ln.get(key) for ln in lines}) > 1:
                line.pop(key, None)
        return line
