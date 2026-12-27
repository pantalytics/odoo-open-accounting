# Copyright 2026 Pantalytics B.V.
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl.html).

"""What pycoda 1.1.0 leaves to do, by the CODA standard 2.6 of Febelfin.

pycoda does not look at the trailer record, takes every structured communication for a
Belgian one, drops a part of what is in it, and does not know a detail of a detail."""

import re

try:
    from coda.parser import CodaParserException, Parser
    from coda.statement import AmountSign, MovementRecordType
except ImportError:
    CodaParserException = AmountSign = MovementRecordType = None
    Parser = object

# Belgian, and Belgian that the bank completed
BELGIAN = ("101", "102")
ISO_11649 = "100"
FOREIGN_CURRENCY = "105"
DIRECT_DEBIT = "127"
# Of French, Dutch and German
LETTERS = "àâäçèéêëîïôöùûüœßñÀÂÄÇÈÉÊËÎÏÔÖÙÛÜŒÑ"


class DamagedFile(Exception):
    """Not what the bank wrote"""


class Text(str):
    """pycoda decodes what it gets as windows-1252"""

    def decode(self, *args):
        return str(self)


def one_space(text):
    return " ".join(text.split())


def decode(data):
    """The standard names no character set. Take the one of Windows (it has all of ISO
    8859-1), or that of DOS when that gives more of the letters that names have."""
    data = data.removeprefix(b"\xef\xbb\xbf")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        pass
    texts = [data.decode(name, "replace") for name in ("windows-1252", "cp850")]
    return max(texts, key=lambda text: sum(text.count(letter) for letter in LETTERS))


def records(data):
    """The records, each as long as the standard says"""
    lines = re.split(r"\r\n|\n|\r", decode(data).replace("\x1a", ""))
    lines = [line.rstrip().ljust(128) for line in lines if line.strip()]
    if any(len(line) > 128 for line in lines):
        raise DamagedFile
    return lines


def _number(text):
    if not re.fullmatch(r"[0-9]+", text):
        raise DamagedFile
    return int(text)


def check_records(lines):
    """Is this all that the bank wrote? The trailer record of a statement has the number
    of records and the totals. Version 1 has another layout."""
    order, count, totals = "", 0, [0, 0]
    version = previous = None
    for line in lines:
        kind = line[0]
        if kind not in "0123489" or (kind == "0") != (order[-1:] in ("", "9")):
            raise DamagedFile
        if kind in "23" and line[1] not in "123":
            raise DamagedFile
        order += kind
        if kind == "0":
            version, count, totals, previous = line[127], 0, [0, 0], None
            order = "0"
        elif kind in "1238":
            count += 1
        if line[:2] == "21":
            # After detail 9999 comes 0000 again: that is no movement of its own
            is_detail = line[2:6] == previous and line[53] in "56789"
            if line[6:10] == "0000" and not is_detail:
                if line[31] not in "01":
                    raise DamagedFile
                totals[int(line[31])] += _number(line[32:47])
            previous = line[2:6]
        # Without a movement there can be no new balance
        if kind == "9" and (
            not re.fullmatch(r"01([23]*8|)4*9", order)
            or (
                version == "2"
                and [count, totals[1], totals[0]]
                != [_number(line[16:22]), _number(line[22:37]), _number(line[37:52])]
            )
        ):
            raise DamagedFile
    if order[-1:] != "9":
        raise DamagedFile


def is_belgian(number):
    """Ten digits, and what is left of them divided by 97"""
    return bool(re.fullmatch(r"[0-9]{12}", number)) and (
        int(number[10:]) == (int(number[:10]) % 97 or 97)
    )


def structured_communication(text):
    """text: the three digits of the kind and what comes after it"""
    kind, body = text[:3], text[3:]
    if kind in BELGIAN and re.fullmatch(r"[0-9]{12}", body[:12]):
        number = f"+++{body[:3]}/{body[3:7]}/{body[7:12]}+++"
        return one_space(f"{number} {body[12:]}")
    if kind == ISO_11649:
        return one_space(body)
    if kind == FOREIGN_CURRENCY and is_belgian(body[45:57]):
        return structured_communication(BELGIAN[0] + body[45:57])
    if kind == DIRECT_DEBIT:
        # What the creditor wrote, or else the mandate
        return one_space(body[79:141]) or one_space(body[44:79])
    return one_space(body)


class CodaParser(Parser):
    def parse(self, value):
        lines = records(value)
        check_records(lines)
        statements = super().parse(Text("\n".join(lines)))
        for statement in statements:
            self._choose_movements(statement)
        return statements

    def _parseHeaderDetails(self, line, statement):
        # A foreign account that is no IBAN has the same place as one that is
        if statement.version == "2" and line[1] == "1":
            line = line[0] + "3" + line[2:]
        return super()._parseHeaderDetails(line, statement)

    def _parseMovementRecord(self, line, statement):
        if line[1] == "1" and line[47:53] == "000000":
            # The value date is not known
            line = line[:47] + line[115:121] + line[53:]
        res = super()._parseMovementRecord(line, statement)
        movement = statement.movements[-1]
        if line[1] == "1":
            movement.raw_communication = ""
            movement.informations = []
            movement.parent = None
            movement.details = []
        if statement.version == "2":
            # A bank cuts a communication where the record is full
            part = {"1": line[62:115], "2": line[10:63], "3": line[82:125]}[line[1]]
            movement.raw_communication += part
            movement.communication = (
                structured_communication
                if movement.communication_is_structured
                else one_space
            )(movement.raw_communication)
        return res

    def _parseInformationRecord(self, line, statement):
        if not statement.movements:
            raise DamagedFile
        res = super()._parseInformationRecord(line, statement)
        info = statement.informations[-1]
        if line[1] == "1":
            info.is_structured = line[39] == "1"
            info.raw_communication = line[40:113]
            statement.movements[-1].informations.append(info)
            return res
        # pycoda leaves out the last 15 positions of record 3.2
        part = line[10:115] if line[1] == "2" else line[10:100]
        if not info.is_structured:
            info.raw_communication += part
            info.communication = one_space(info.raw_communication)
        elif line[1] == "2":
            known = info.communication.removesuffix(one_space(line[10:100]))
            info.communication = known + one_space(part)
        return res

    def _choose_movements(self, statement):
        """The bank moved the amount of the first record of a movement. Its details take
        the place of it when they add up to it, and so do the details of a detail."""
        for movement in statement.movements:
            movement.type = MovementRecordType.NORMAL
        start = 0
        while start < len(statement.movements):
            head = statement.movements[start]
            end = start + 1
            while (
                end < len(statement.movements)
                and statement.movements[end].ref_move == head.ref_move
            ):
                end += 1
            details = []
            for movement in statement.movements[start + 1 : end]:
                parent = head
                if movement.transaction_type == 9 and details:
                    if details[-1].transaction_type == 7:
                        parent = details[-1]
                movement.parent = parent
                parent.details.append(movement)
                if parent is head:
                    details.append(movement)
            self._choose(head)
            start = end

    def _choose(self, head):
        if not head.details:
            return
        if round(sum(map(self._signed, head.details)) - self._signed(head), 3):
            self._leave_out(head.details)
            return
        head.type = MovementRecordType.GLOBALISATION
        for movement in head.details:
            self._choose(movement)

    def _leave_out(self, movements):
        for movement in movements:
            movement.type = MovementRecordType.GLOBALISATION
            self._leave_out(movement.details)

    @staticmethod
    def _signed(movement):
        is_debit = movement.transaction_amount_sign == AmountSign.DEBIT
        return -movement.transaction_amount if is_debit else movement.transaction_amount
