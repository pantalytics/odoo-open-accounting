# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""Makes CODA files by the standard 2.6 of Febelfin, and reads them back without pycoda.
All names are made up, and the accounts are the examples of the IBAN registry or have bank
code 000."""

FIRST, SECOND = "BE68539007547034", "BE71096123456769"
DUTCH, GERMAN = "NL91ABNA0417164300", "DE89370400440532013000"
PAYER = "BE43000000000101"


def cents(amount):
    return f"{round(abs(amount) * 1000):015}"


def sign(amount):
    return "1" if amount < 0 else "0"


def fixed(*parts):
    """(first position, text), positions as the standard counts them"""
    line = [" "] * 128
    for position, text in parts:
        assert position - 1 + len(text) <= 128
        line[position - 1 : position - 1 + len(text)] = text
    return "".join(line)


def move(
    amount,
    text="",
    kind="0",
    ref=None,
    name="",
    account="",
    day="100924",
    value=None,
    structured=False,
    infos=(),
    customer="",
    nr=None,
    detail=0,
):
    """One movement record with its parts, and its information records"""
    return {**locals(), "infos": list(infos)}


def movement_lines(number, vals):
    nr, detail = f"{vals['nr'] or number:04}", f"{vals['detail']:04}"
    ref = f"BANKREF{number:014}" if vals["ref"] is None else vals["ref"]
    text = vals["text"].ljust(149)
    code = vals["kind"] + "0150000"
    second = text[53:106].strip() or vals["customer"]
    third = text[106:149].strip() or vals["name"] or vals["account"]
    link = "1" if vals["infos"] else "0"
    lines = [
        fixed(
            (1, "21" + nr + detail),
            (11, ref),
            (32, sign(vals["amount"]) + cents(vals["amount"])),
            (48, vals["value"] or vals["day"]),
            (54, code),
            (62, "1" if vals["structured"] else "0"),
            (63, text[:53]),
            (116, vals["day"] + "001"),
            (125, "0" + ("1" if second or third else "0")),
            (128, link),
        )
    ]
    if second:
        lines.append(
            fixed(
                (1, "22" + nr + detail),
                (11, text[53:106]),
                (64, vals["customer"]),
                (126, "1" if third else "0"),
                (128, link),
            )
        )
    if third:
        account = vals["account"]
        lines.append(
            fixed(
                (1, "23" + nr + detail),
                (11, account),
                (45 if len(account) > 12 else 24, "EUR" if account else ""),
                (48, vals["name"]),
                (83, text[106:149]),
                (126, "0"),
                (128, link),
            )
        )
    for info in vals["infos"]:
        is_structured, words = info if isinstance(info, tuple) else (False, info)
        words = words.ljust(268)
        parts = [words[:73], words[73:178], words[178:268]]
        while len(parts) > 1 and not parts[-1].strip():
            parts.pop()
        for part, content in enumerate(parts, 1):
            head = (1, f"3{part}" + nr + f"{vals['detail'] + 1:04}")
            if part == 1:
                lines.append(
                    fixed(
                        head,
                        (11, ref),
                        (32, code),
                        (40, "1" if is_structured else "0"),
                        (41, content),
                        (126, "0"),
                        (128, "0"),
                    )
                )
            else:
                lines.append(fixed(head, (11, content), (126, "0"), (128, "0")))
    return lines


def account_part(account, structure, currency):
    if structure == "0":
        return account.ljust(13) + currency.ljust(24)
    return account.ljust(34) + currency


def coda(
    account=FIRST,
    start=0,
    moves=(),
    end=None,
    number="001",
    paper="001",
    structure=None,
    currency="EUR",
    last=True,
    old_day="090924",
    new_day="100924",
    free=(),
    records=None,
    debit=None,
    credit=None,
    version="2",
    empty=False,
):
    """One statement as text. What is not given is made right."""
    structure = structure or ("2" if account.startswith("BE") else "3")
    number_and_currency = account_part(account, structure, currency)
    lines = [
        fixed(
            (1, "1" + structure + paper + number_and_currency),
            (43, sign(start) + cents(start) + old_day),
            (65, "TEST COMPANY"),
            (91, "Current account"),
            (126, number),
        )
    ]
    count = 0
    own = []
    for vals in moves:
        count += vals["nr"] is None and not vals["detail"]
        lines += movement_lines(count, {**vals, "nr": vals["nr"] or count})
        if not vals["detail"]:
            own.append(vals["amount"])
    if not empty:
        end = start + sum(own) if end is None else end
        lines.append(
            fixed(
                (1, "8" + paper + number_and_currency),
                (42, sign(end) + cents(end) + new_day),
                (128, "1" if free else "0"),
            )
        )
    total = len(lines) if records is None else records
    lines += [
        fixed((1, f"4 {n:04}0000"), (33, text), (128, "0"))
        for n, text in enumerate(free, 1)
    ]
    debits = -sum(a for a in own if a < 0) if debit is None else debit
    credits_ = sum(a for a in own if a > 0) if credit is None else credit
    head = fixed(
        (1, "0000010092400005"),
        (25, "TESTFILE"),
        (35, "TEST COMPANY"),
        (61, "TESTBEBB"),
        (72, "00000000000"),
        (84, "00000"),
        (128, version),
    )
    tail = fixed(
        (17, f"{total:06}{cents(debits)}{cents(credits_)}"),
        (1, "9"),
        (128, "2" if last else "1"),
    )
    return "\n".join([head, *lines, tail]) + "\n"


def figures(text):
    """What the bank says, read by the positions of the standard only: for each statement
    the account, the old and new balance and the amounts that make the difference, all in
    thousandths. Details have another number than 0000, and count for nothing here."""
    found = []
    for line in text.replace("\r", "\n").split("\n"):
        if line[:1] == "1":
            found.append(
                {
                    "account": line[5:39].split()[0],
                    "old": int(line[43:58]) * (-1 if line[42] == "1" else 1),
                    "moves": [],
                }
            )
        elif line[:2] == "21" and line[6:10] == "0000":
            found[-1]["moves"].append(int(line[32:47]) * (-1 if line[31] == "1" else 1))
        elif line[:1] == "8":
            found[-1]["new"] = int(line[42:57]) * (-1 if line[41] == "1" else 1)
        elif line[:1] == "9":
            found[-1]["debit"], found[-1]["credit"] = int(line[22:37]), int(line[37:52])
    return found
