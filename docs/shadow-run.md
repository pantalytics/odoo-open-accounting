# Shadow run: our VAT return next to Odoo's

Before a customer files a return made by `pan_l10n_nl_books`, run the module
for one or more quarters next to the accounting the customer already has, and
let an accountant compare the two returns period by period. This page says how.

## Where

On a **staging copy** of the customer's database, never on production. A
copy is restored from a recent backup and neutralised by the host
(Cloudpepper, Odoo.sh) so it sends no mail and runs no bank sync.

Installing the module adds no journal entries and changes no posted entry. It adds
taxes and corrects Odoo's (README, "The taxes"); entries that are there keep theirs. An upgrade
from before 19.0.1.4.0 leaves a note on posted returns whose turnover has the
other sign now; the returns stay as they are. Pressing
Compare with Odoo writes its own comparison lines and nothing else. Both are
checked by tests (`tests/test_compare.py`: `test_install_adds_no_journal_entry`
and `test_compare_writes_no_journal_entry`, which compares every row of
`account_move` and `account_move_line` before and after).

Two buttons on the return do write to entries, and they are the reason this
happens on a copy: **Post** links the period's entries to the return and locks
them, and **Reset to draft** unlinks them again.

## Each period

1. Open Invoicing > Reporting > Netherlands > VAT returns and ICP, press New,
   check the dates (the last period that is over), press **Update**.
2. Open the tab **Compare with Odoo** and press **Compare with Odoo**. You get
   one row per amount of the return (turnover and VAT for each rubriek, 1a to
   5g): our amount, Odoo's amount for the same company and period, and the
   difference. Rows that differ are red. The line at the top says "All
   rubrieken equal." or which rubrieken differ.
3. Note where Odoo's amounts came from (the field "Odoo's amounts from"):
   - **Community**: this module evaluates Odoo's own Dutch tax report
     definition (`l10n_nl`, the same lines and tags Odoo Enterprise shows).
   - **Enterprise**: Odoo Enterprise's report engine computed them. This path
     has not been tested against a real Enterprise yet; check one period by
     hand against Accounting > Reporting > Tax Return the first time.
4. Explain every red row in writing, in the period's file with the accountant.
5. Compare the ICP tab with the ICP the customer filed, and read "Before you
   file".

## Differences to expect

- **5g.** Ours is 5c + 5d (OCA). Odoo's is 5c - 5d - 5e - 5f. They agree
  until something lands in 5e or 5f. Open fiscal question 2 in the README.
- **5d, 5e, 5f.** Ours counts them with the opposite sign of Odoo's. No tax
  in Odoo's Dutch chart puts an amount there, so this shows only when
  somebody tagged one by hand.
- **Invoice date or accounting date.** Odoo's report takes the accounting
  date. Ours takes the invoice date when the company files on the invoice
  basis, and also takes older entries included from the tab "Past
  Undeclared Moves". A bill dated in one quarter and booked in the next
  shows up here.
- **Journal items without a tax.** Ours only reads items with a tax on them;
  Odoo reads every item with a Dutch tax tag, such as private use at 1d that
  was booked by hand. "Before you file" names those entries with the rubriek and
  the amount to add.
  An invoice line with no tax and no tag is on neither: "Before you file" names it.
- **The taxes we corrected.** Not a difference in this tab: both sides read the grids on the
  same entries. A database without this module, next to this one, does differ on new entries:
  its return has services outside the EU at 3a, imports without a permit at 4a, services on
  Dutch real estate from the EU at 4b, and credit notes at another rate at 1c.
- **Rounding.** The comparison is in cents. Whole euros are on the return tab.

## Signed off

A period is signed off when the accountant has, in writing:

- checked that every rubriek is equal, or that every difference is explained
  (one of the reasons above, or another one written down), and
- agreed that the amounts on our return are the ones to file.

A customer files with this module once the accountant has signed off at least
one full quarter, and only after a release has been reviewed by an accountant
(README, "To be checked by an accountant"). Until then the customer files the
way they did before, and our return stays on the copy.
