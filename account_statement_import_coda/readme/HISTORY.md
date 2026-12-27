## 19.0.1.1.0 (2026-12-27)

Changes by Pantalytics:

- A file that is cut off or changed is refused: the records are counted, and the totals
  of the trailer record are checked.
- A file with several accounts: each statement goes to its own account. All went to the
  first one.
- A statement goes to the bank journal with exactly its account number, in its currency
  and in the company that is chosen. A part of a number was enough, the first of several
  journals was taken, and one of another company too. A Belgian number of 12 digits is
  still found in its IBAN.
- A statement without an account number, or with only punctuation there, goes to the
  journal that was chosen, and to none from the menu. One such statement between others
  that have a number is refused.
- The details of a detail (types 7 and 9) were booked on top of it. Details that do not
  add up to their total are not booked: the total is.
- Only a Belgian structured communication becomes `+++123/4567/89002+++`. The digits of a
  card or a direct debit did too, and an ISO 11649 reference (RF) was cut.
- A communication over several records keeps its words, and all of record 3.2.
- A value date that is not known (000000) and a foreign account that is no IBAN are read.
- Accents in the character sets of DOS and in UTF-8.
- An account is found when its number was typed with spaces.
- A transaction without a communication has another label than its number in the file.
- Information records belong to the movement before them, also without a bank reference.
- Dutch and French.

## 19.0.1.0.0

- Port to 19.0 (OCA pull request 299).
