# Copyright 2026 Pantalytics B.V.
# License LGPL-3.0 or later (https://www.gnu.org/licenses/lgpl).

"""Every amount of a CODA file once, or nothing and a message that says why."""

from odoo.tests import tagged

from .coda import FIRST, SECOND, coda, figures, fixed, move
from .common import CodaCommon


@tagged("post_install", "-at_install")
class TestCodaFigures(CodaCommon):
    def test_negative_balances(self):
        for number, (start, amounts) in enumerate(
            ((-100, [30.5]), (-69.5, [100]), (30.5, [-40.25, -0.01])), 1
        ):
            self.load_all(
                coda(
                    start=start,
                    moves=[move(amount, f"n{number}") for amount in amounts],
                    number=f"00{number}",
                    paper=f"00{number}",
                )
            )
        self.assertEqual(self.booked(self.first), [-40.25, -0.01, 30.5, 100.0])

    # Totals with details -----------------------------------------------------------

    def detail(self, amount, text, kind, detail, **vals):
        return move(amount, text, kind, nr=1, detail=detail, **vals)

    def test_total_with_details(self):
        for total, kind in (("1", "5"), ("2", "6"), ("3", "8")):
            with self.subTest(kind=total), self.cr.savepoint() as savepoint:
                lines, told = self.load_all(
                    coda(
                        moves=[
                            move(100, "all", total, nr=1),
                            self.detail(60, "Ann", kind, 1, name="ANN"),
                            self.detail(45, "Bob", kind, 2, name="BOB"),
                            self.detail(-5, "", kind, 3),
                            move(7, "next", nr=2),
                        ]
                    )
                )
                self.assertEqual(lines.mapped("amount"), [60.0, 45.0, -5.0, 7.0])
                self.assertEqual(
                    lines.mapped("payment_ref"), ["Ann", "Bob", "all", "next"]
                )
                self.assertFalse(told)
                savepoint.rollback()

    def test_total_without_details(self):
        for total in "123":
            with self.subTest(kind=total), self.cr.savepoint() as savepoint:
                lines, _told = self.load_all(
                    coda(moves=[move(100, "all", total), move(-20, "b", total)])
                )
                self.assertEqual(lines.mapped("amount"), [100.0, -20.0])
                savepoint.rollback()

    def test_details_of_details(self):
        """Type 7 is a detail of a total, with details of type 9 of its own"""
        moves = [
            move(100, "all", "2", nr=1),
            self.detail(40, "simple", "6", 1),
            self.detail(60, "part", "7", 2),
            self.detail(25, "a", "9", 3),
            self.detail(35, "b", "9", 4),
        ]
        lines, _told = self.load_all(coda(moves=moves))
        self.assertEqual(lines.mapped("payment_ref"), ["simple", "a", "b"])
        # They do not add up to the part, so the part it is
        moves[3] = self.detail(20, "a", "9", 3)
        lines, told = self.load_all(
            coda(
                moves=[{**one, "ref": f"X{n}"} for n, one in enumerate(moves)],
                start=100,
                number="002",
                paper="002",
            )
        )
        self.assertEqual(lines.mapped("payment_ref"), ["simple", "part"])
        self.assertEqual(lines.mapped("amount"), [40.0, 60.0])
        self.assertIn("(2 payments)", "".join(told))

    def test_details_that_do_not_add_up(self):
        """The bank moved one amount: book that, and keep what the details say"""
        lines, told = self.load_all(
            coda(
                moves=[
                    move(100, "all", "2", nr=1),
                    self.detail(60, "", "6", 1, name="ANN"),
                    self.detail(0, "Order 8", "6", 2, name="BOB"),
                ]
            )
        )
        self.assertEqual(lines.amount, 100.0)
        self.assertEqual(lines.payment_ref, "all")
        for words in ("ANN", "BOB", "Order 8"):
            self.assertIn(words, lines.narration)
        self.assertIn("one transaction", "".join(told))
        self.assertIn("100.0 (2 payments)", "".join(told))

    def test_more_than_9999(self):
        """The count of movements, and of the details of one, starts again at 0000"""
        moves = [
            move(2, "all", "2", nr=1),
            self.detail(1, "a", "6", 9999),
            self.detail(1, "b", "6", 0),
            move(3, "c", nr=9999),
            move(4, "d", nr=1),
        ]
        text = coda(moves=moves, end=9, credit=9)
        lines, _told = self.load(text)
        self.assertEqual(lines.mapped("amount"), [1.0, 1.0, 3.0, 4.0])

    def test_a_file_with_details_only(self):
        """A "separate application" has no balances: the total is in the usual file"""
        text = self.refused(
            coda(moves=[move(60, "a", "6"), move(40, "b", "6")], start=0, end=0)
        )
        self.assertIn("does not add up", text)

    # What was damaged ----------------------------------------------------------------

    def test_figures_that_do_not_fit(self):
        moves = [move(10, "one"), move(-3, "two")]
        good = coda(moves=moves)
        self.assertEqual(figures(good)[0]["new"], 7000)
        for what in (
            {"records": 9},
            {"records": 3},
            {"debit": 4},
            {"credit": 11},
            {"debit": 0, "credit": 7},
        ):
            with self.subTest(what=what):
                self.assertIn("damaged", self.refused(coda(moves=moves, **what)))
        text = self.refused(coda(moves=moves, end=8))
        self.assertIn("does not add up", text)
        self.load_all(good)

    def test_a_line_that_is_gone_twice_or_moved(self):
        good = coda(
            moves=[move(10, "x" * 120, infos=["info"]), move(10, "two"), move(-3, "3")]
        ).splitlines()
        for n in range(len(good)):
            with self.subTest(n=n, line=good[n][:10]):
                self.refused("\n".join(good[:n] + good[n + 1 :]))
                self.refused("\n".join(good[: n + 1] + good[n:]))
        self.refused("\n".join([good[0], good[2], good[1], *good[3:]]))

    def test_half_a_file(self):
        """Cut anywhere, also between two statements of which the first is whole"""
        text = coda(moves=[move(10, "one", infos=["info"]), move(-3, "two")])
        for end in range(0, len(text), 13):
            cut = text[:end]
            if len(cut.splitlines()[-1:] and cut.splitlines()[-1]) >= 52 and (
                cut.splitlines()[-1][0] == "9"
            ):
                continue  # only blanks are gone
            with self.subTest(end=end):
                self.refused(cut)
        both = text + coda(SECOND, moves=[move(5, "three")])
        for end in range(len(text) + 1, len(both) - 78, 41):
            with self.subTest(end=end):
                self.assertIn("damaged", self.refused(both[:end]))

    def test_a_statement_that_should_follow(self):
        """Cut exactly after a statement: what is there is whole, and more was coming"""
        first = coda(moves=[move(10, "one")], last=False)
        second = coda(SECOND, moves=[move(5, "three")])
        lines, told = self.load(first)
        self.assertEqual(lines.mapped("amount"), [10])
        self.assertIn("more statements follow", " ".join(told))
        _lines, told = self.load(first + second)
        self.assertNotIn("more statements follow", " ".join(told))

    def test_an_empty_file(self):
        for content in (b"", b"\n \n", b"0", b"\0" * 300):
            with self.subTest(content=content[:5]):
                self.refused(content)
        # Of a day without movements, with and without a free communication
        for empty in (coda(empty=True), coda(start=5, free=["Hello"])):
            self.assertIn("no transactions", self.refused(empty))

    def test_garbage_in_a_number(self):
        good = coda(moves=[move(12.34, "one")])
        amount = "0" + "12340".zfill(15)
        for bad in (" " * 16, "0" + "1234O".zfill(15), "2" + "12340".zfill(15)):
            with self.subTest(bad=bad):
                self.refused(good.replace(amount, bad, 1))

    def test_an_unknown_version(self):
        self.assertIn("V3", self.refused(coda(moves=[move(10, "a")], version="3")))

    # How it was written ----------------------------------------------------------------

    def test_line_ends_and_blanks(self):
        for number, change in enumerate(
            (
                lambda text: text.replace("\n", "\r\n"),
                lambda text: text.replace("\n", "\r"),
                lambda text: text.rstrip("\n"),
                lambda text: text + " \r\n" * 200,
                lambda text: text + "\x1a",
                lambda text: text.replace("\n", "  \n"),
                lambda text: "\ufeff" + text,
            ),
            1,
        ):
            with self.subTest(number=number):
                data = coda(
                    moves=[move(number, f"n{number}")],
                    number=f"{number:03}",
                    paper=f"{number:03}",
                )
                lines, _told = self.load(change(data))
                self.assertEqual(lines.mapped("amount"), [number])
                self.assertEqual(lines.payment_ref, f"n{number}")

    def test_accents(self):
        for number, encoding in enumerate(
            ("latin-1", "windows-1252", "cp850", "utf-8"), 1
        ):
            for words, name in (
                ("Café à Liège, reçu", "ZOË MÜLLER"),
                ("Hôtel de l'Aéroport", "FRANÇOIS"),
            ):
                with self.subTest(encoding=encoding, words=words):
                    data = coda(
                        moves=[move(5, words, name=name, ref=f"{encoding}{name[:3]}")],
                        number=f"{number:03}",
                        paper=f"{number:03}",
                    )
                    lines, _told = self.load(data.encode(encoding))
                    self.assertEqual(lines.payment_ref, words)
                    self.assertEqual(lines.partner_name, name)
                    self.assertEqual(lines.amount, 5.0)

    # Every kind of record of version 2.6 -------------------------------------------------

    def test_value_date_not_known(self):
        lines, _told = self.load_all(coda(moves=[move(10, "one", value="000000")]))
        self.assertEqual(str(lines.date), "2024-09-10")

    def test_structured_communications(self):
        """Only a Belgian one becomes a Belgian one"""
        in_dollars = "105" + "0" * 42 + "USD" + "090933755493" + "US" + "0" * 15
        debit = "127" + "100924110" + "BE00CREDITOR".ljust(35) + "MANDATE-1".ljust(35)
        kinds = {
            "101090933755493": "+++090/9337/55493+++",
            in_dollars: "+++090/9337/55493+++",
            debit + "Subscription " + "z" * 40: "Subscription " + "z" * 40,
            debit: "MANDATE-1",
            "103000000001234": "000000001234",
        }
        for kind in "106 108 111 113 114 115 121 122 123 124 125 126 199".split():
            kinds[kind + "240000113801000 X"] = "240000113801000 X"
        lines, _told = self.load_all(
            coda(moves=[move(1, text, structured=True) for text in kinds])
        )
        self.assertEqual(lines.mapped("payment_ref"), list(kinds.values()))

    def test_without_words(self):
        """What says most about it, and never only a number of a line"""
        moves = [
            move(1, "", customer="E2E-1", name="ANN", infos=["Words"]),
            move(2, "", customer="E2E-1", name="ANN"),
            move(3, "", name="ANN", infos=[(True, "001ANN ANDERS")]),
        ]
        lines, _told = self.load_all(coda(moves=moves))
        self.assertEqual(lines.mapped("payment_ref"), ["Words", "E2E-1", "ANN"])

    def test_information_of_the_right_movement(self):
        """Also when the bank gives no reference, or the same one"""
        moves = [
            move(1, "a", ref="", infos=["about a", (True, "001ANN ANDERS")]),
            move(2, "b", ref="", infos=["about b"]),
        ]
        lines, _told = self.load_all(coda(moves=moves))
        first, second = lines.mapped("narration")
        self.assertIn("about a", first)
        self.assertIn("ANN ANDERS", first)
        self.assertNotIn("about b", first)
        self.assertNotIn("about a", second)

    def test_unknown_codes(self):
        """An unknown family is booked, an unknown record is no CODA"""
        good = coda(moves=[move(10, "one")])
        lines, _told = self.load_all(good.replace("00150000", "09999999", 1))
        self.assertEqual(lines.amount, 10.0)
        for start in ("24", "34", "5 ", "7 "):
            extra = fixed((1, start + "00010000"), (128, "0"))
            text = coda(moves=[move(10, "one")], records=4 if start[0] in "23" else 3)
            place = text.index("\n8") + 1
            self.assertIn(
                "damaged", self.refused(text[:place] + extra + "\n" + text[place:])
            )

    def test_random_files(self):
        """Many files, read back by the positions of the standard"""
        start, amount = 0, 7919
        for number in range(1, 13):
            moves = []
            for _n in range(number):
                amount = amount * 48271 % 2147483647
                moves.append(move((amount % 200001 - 100000) / 100, f"p{amount}"))
            text = coda(
                FIRST, start, moves, number=f"{number:03}", paper=f"{number:03}"
            )
            self.load_all(text)
            start = figures(text)[0]["new"] / 1000
        self.assertEqual(len(self.booked(self.first)), 78)
