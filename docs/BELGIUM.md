# Belgium

What `pan_l10n_be_books` does, why, and what nobody has proven yet. Sources were read on
27 December 2026.

## Not proven

1. **The XML file is not checked against Intervat's schema.** The site of the FPS Finance
   refuses scripts, so nobody fetched it. The file follows `NewTVA-in_v0_9.xsd`, which
   OCA/l10n-belgium had in its public history in 2021 (commit 6e7b846); the schema with the
   common types that it imports was never there, so the longest name, street or phone that
   Intervat takes is unknown. The return shows "Not checked against the schema" until a person
   puts the files in `pan_l10n_be_books/data/intervat` (steps in the README there). Then
   Check Again on a closed return is enough.
2. **No return was filed with it.** A Belgian accountant has to compare one month or quarter
   with a return that was really filed.
3. The printed form and the FPS notice could not be read. The Dutch and French names of the
   grids are those of the 2021 schema.

## How the return works

- **Amounts** are the tax grids of Community's `l10n_be` on posted entries with an accounting
  date in the period. Nobody types an amount. A regularization is a journal entry with a grid.
  A test compares grids, signs and carry-over with Community's own report definition.
- **Credit notes received** come off 81 to 83 (and 86 to 88) and are shown in 84 or 85 as
  well. The schema says so for 81 to 83: "compte tenu des notes de crédit reçues". Credit
  notes issued leave 01 to 47 as they are and go to 48 or 49, their VAT to 64.
- **Below zero** in 81, 82, 83, 86, 87 or 88: the return has zero, and the rest is taken off
  the next return. That is what Community's report does. In any other grid a negative amount
  stops the closing and names its entries: a wrong one, or a deposit deducted at another rate,
  which belongs on a credit note.
- **Closing** keeps the amounts, ties the entries to the return, books the VAT accounts (411,
  451) to 4112 or 4512, and sets the tax lock date. It stops when the VAT accounts and the
  grids differ, and names the entries. Points that a person has to judge are asked first and
  kept on the return. Returns close in order of period: a later one takes over what an earlier
  one left below zero. The closing entry goes back with the return only. VAT for the One Stop
  Shop (`l10n_eu_oss`) stays on its account: that is another return.
- **One closing.** `pan_accounting_tax_closing` does not run next to this return: a Belgian company has no Tax
  Closings, and the server refuses one. For a period that was closed there before this app came:
  reset that closing, delete it, and close the period with the return. The tax lock date stays.
- **Two people at once**: the second one who closes or corrects a period waits, and sees what the first did.
- **Back to draft** works on the last closed return that is not filed. The closing entry is
  cancelled, or reversed when its journal is hashed, and the lock date goes back. A return
  marked as filed by mistake, or refused by Intervat, goes back with Not Filed as long as it has
  no Intervat reference.
- **Correcting a filed return** gives a new one for the whole period that replaces it, until
  the deadline. Whoever starts it can book in that period meanwhile, nobody else. Its closing
  entry has the difference only, on 4512 and 4112 each, so that both have what the last version
  says. An entry that gets a later date is on the return of that date. After the deadline there is no corrective return (royal
  decree no. 1, article 17 § 4, since 2025): what changed goes on the next one.
- **First return**: names the date from which there are older entries with a grid, if nothing
  was locked before. Set the tax lock date to the end of the last period that was filed in
  another program, and only what is after that counts.
- **Late entries**: Odoo moves a late invoice to the first open period by itself. What was let
  through all the same is named on the next return, with Include Earlier Entries to add it.
  Entries of a closed return that changed are named on the next return only, with the
  difference per grid: whoever closes that one has seen it.
- **Deadline**: the 20th after a month, or the next working day; the 25th after a quarter, and
  that day does not move (circular 2025/C/6). Two advisers say that it does: we follow the
  circular.
- **Refund**: only from 50 euros (royal decree no. 4, article 8/1). That the last six months
  were filed on time is for the person to know. What is not refunded goes to the provision
  account at the FPS (4118), never to the next return: that entry is not made here.
- **Companies**: a branch without a VAT number of its own, or with that of its company, is on
  the return of the company. One with its own number files itself; a "/" as VAT number is none. The
  lock date of its company holds for it too, as Odoo has it: close such a branch first, the company says so. A company with another
  fiscal country than Belgium files no return here, so a Dutch and a Belgian company in one
  database each keep their own. The menus follow the selected companies: Belgian returns only show for a Belgian
  company, or for one that still has them, and with "(BE)" next to a company of another country.

## The listings

`l10n_be_vat_reports` is OCA's module of 18.0, ported to 19.0 here under its own licence
(AGPL-3) and authors; what changed is in its `readme/HISTORY.md`.

- **Intra-Community listing**: from the button on the return, for the same period. The return
  compares its total with grids 44 and 46 less 48, and names customers without a valid VAT
  number of another EU country. Those stop the file, not the return.
- **Annual client listing**: Reporting > Taxes & Fiscal. Belgian customers above 250 euros a year.
  Exactly 250 is not listed; sources do not agree on that.
- Its XML is checked with the schemas that OCA ships, but these import two files that OCA does
  not have: `IntervatInputCommon_v0_9.xsd` and `IntervatIsoTypes_v0_9.xsd`. A person puts them in
  `l10n_be_vat_reports/reports`; until then the files are made without that check.
- A credit note on an earlier period counts in the period of the credit note. The schema has
  a `CorrectingPeriod` for it, which is not used yet.

## Returns that are due, and the end of the year

With `pan_accounting_year_end`:

- Tax Returns Due and the closing checklist have the VAT return of every month or quarter, the
  intra-Community listing of a period with such supplies, and the annual client listing before 31 March when a
  Belgian customer is above the minimum.
- The return is done when it is marked as filed, not when it is closed. Nothing records that a listing was
  filed at Intervat: press **Mark as Filed** on its line.
- The deadline of the intra-Community listing is that of the return. The dates of both listings come from
  secondary sources.
- The sheet that puts the turnover next to the VAT returns is for Dutch companies only. A Belgian company
  gets revenue per account and turnover per tax.

## Checks

"Grid 54 is not the VAT on grids 01, 02 and 03" and the four others with 21% are the control
rules of OCA's `l10n_be_mis_reports`, with its tolerance of 62 euros. For grid 59 OCA has
half of 81 to 85 and Accountable 21%: we warn at 21%. The checks of grid 00, and of 55, 56
and 57 without an amount, are warnings that Accountable describes. All of them are for the
person to judge, none stops the closing.

## Bank files

A CODA file goes the way of every bank file:

- The journal is the one with the whole account number, in the currency of the statement and in the current
  company. A Belgian number without IBAN is found when its check number is right.
- An account that is in the file and not in the books of this company is skipped by name, also when it is in
  those of another company that is ticked: import the file again there. When nothing is left, the file is
  refused with the reason.
- Two journals with the same number: start from the card of the right one. One statement without a number between
  others that have one: the file is refused, and the statement is named.
- A file with several accounts can be imported from the card of any of them.
- The general import messages come from `pan_accounting` and show bare amounts and dates in some of them.

## French

The modules a Belgian company uses are in French too, with the words of Belgian bookkeeping (note de crédit,
extrait de compte, clôture, lettrage). So are the menus and screens of the OCA that they use, as far as OCA has no
French of its own. **No French-speaking bookkeeper has read it.** What stays in English: names of technical
fields, and reports of the OCA here and there.

## Scenarios

Ids as in [SCENARIOS.md](SCENARIOS.md); all are unit tests of `pan_l10n_be_books` unless noted.

| Id | Who | What | Expected | Covered |
|---|---|---|---|---|
| BE1 | bookkeeper | every rate, reverse charge, EU, import, non-deductible VAT, credit notes, currency, rounding, VAT on payment | equal to a calculation without Odoo | TestAmounts |
| BE2 | bookkeeper | credit notes larger than the bills | zero, the rest on the next return | TestAmounts; from quarter to month and over a new year by hand, 27-12-2026 |
| BE3 | bookkeeper | closes a return | VAT accounts empty, 4512 or 4112 as the return says, period locked | TestClosing |
| BE4 | bookkeeper | resets, cancels or deletes the closing entry by itself | refused | TestClosing |
| BE5 | bookkeeper | somebody books while a return is on the screen | asked to update first | TestClosing |
| BE6 | bookkeeper | corrects a filed return, once or twice, before the deadline | a whole new return, entry of the difference only | TestCorrection |
| BE7 | bookkeeper | moves an invoice to the next quarter in a correction | off this return, on the next | TestCorrection |
| BE8 | bookkeeper | gives up a correction, or it is past the deadline | period locked again | TestCorrection |
| BE9 | bookkeeper | a late bill, a draft, an entry on one side only, a missing return | named | TestWarnings |
| BE10 | bookkeeper | listing of the same period | adds up to grids 44 and 46 less 48 | TestWarnings, tests of `l10n_be_vat_reports` |
| BE11 | administrator | two Belgian companies, branches, a Dutch company with its own return | each its own | TestCompanies |
| BE12 | invoicing, auditor, other company | opens or changes a return | no access, or reading only | TestAccess |
| BE13 | bookkeeper | file for Intervat, corrections and refund included | fits a stand-in of the schema | TestIntervat |
| BE14 | administrator | uninstalls with closed returns | no error, entries stay | by hand, 27-12-2026 |
| BE15 | bookkeeper | makes the next return while the last one is not over yet | the period after it, not one that exists | TestCompanies |

## Left out on purpose

- Grid 91, the December advance: abolished in 2021 according to RSM. OCA still offers it.
- A screen that compares the return with Odoo's, as the Dutch module has: both read the same
  grids, so there is nothing to compare.
- A foreign company with a Belgian VAT number, VAT units, and representatives in the file.
- The payment itself and its structured communication: the algorithm could not be read.

## In Community, to know

- The VAT lines of a credit note on an EU, co-contractor or import purchase have no grid. With
  full deduction both sides are equal, so 55 and 59 stay as they were and the balance is right.
- `21% EU S. 50%` puts the VAT that cannot be deducted in 88 too, not in 82 only.
- The refund of some half deductible taxes uses grid 62 instead of 63.

## A part for both countries

Little is shared yet: the list of returns that are due, and the rule that one return closes a
company ([COUNTRY-RETURNS.md](COUNTRY-RETURNS.md)). The two modules do the same in these places,
and a third country would too. Then they belong in a module of their own,
`pan_account_vat_return`, with the grids, the rules and the file left to the country:

| Part | Netherlands | Belgium |
|---|---|---|
| Drafts of the period, late entries, returns that miss or are open | `up_to_date.py` | `checks.py` |
| "Entries changed. Press Update." and changed after closing | `up_to_date.py` | `vat_return.py`, `checks.py` |
| Asking before closing what is open | `wizards/vat_confirm.py` | `wizards/vat_confirm.py` |
| Tying entries to a return, lock date | OCA's `l10n_nl_tax_statement` | `vat_return.py`, `closing.py` |
| Closing entry | `pan_l10n_nl_tax_closing`, on `pan_accounting_tax_closing` | `closing.py` |
| Return that corrects a filed one | not there | `closing.py` |

The Dutch module ties entries with a normal write, and Odoo then marks each as changed by
hand (`is_manually_modified`). Belgium does it in one statement, which leaves them alone.

## Sources

- Odoo Community 19.0, `l10n_be` (LGPL-3): taxes, grids, accounts, report.
- OCA/l10n-belgium (AGPL-3): `l10n_be_mis_reports` for the control rules and
  `NewTVA-in_v0_9.xsd` for the file. Facts, no code.
- Circular 2025/C/6 on the VAT chain, and the FPS notice on the provision account, as
  republished on blog.forumforthefuture.be.
- Accountable's list of Intervat messages; AFAS on negative grids; RSM on grid 91.

Written by Rutger's AI agent (Pantalytics), not reviewed by a human.
