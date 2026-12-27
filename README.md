# Open Accounting

Apps for Odoo 19 Community, one on top of the other:

- **Accounting** (`pan_accounting`): what a bookkeeper needs besides
  Community's invoices and journal entries, for any country.
- **Dutch Bookkeeping** (`pan_l10n_nl_books`): VAT return, ICP declaration and
  XAF audit file for a Dutch company. It installs with or without the first.
- **Belgian Bookkeeping** (`pan_l10n_be_books`): VAT return with its closing entry and
  Intervat file, and the intra-Community and annual client listings for a Belgian company.
  It installs with or without the others. See [docs/BELGIUM.md](docs/BELGIUM.md), also for
  what is not proven yet.
- **CODA** (`account_statement_import_coda` from the OCA, with `pan_l10n_be_coda` for the
  import screen of `pan_accounting`): bank files of Belgian banks. Needs the Python library
  in `requirements.txt`; the other apps do without.

# Accounting (`pan_accounting`)

One install brings the OCA modules below, puts them in one Accounting menu and
sets them up, so a user with the access right **Accounting: Bookkeeper** can
work through a month:

| Work | Menu | Module (OCA, 19.0) |
|---|---|---|
| Import a bank statement: CAMT.053, OFX, CSV and Excel | Accounting > Import Bank Statement | `account_statement_import_camt`, `_ofx`, `_sheet_file` (bank-statement-import) |
| Match it with invoices and bills | Accounting > Bank Transactions, Reconcile | `account_reconcile_oca` (account-reconcile) |
| Remind customers who pay late | Follow-up | `account_credit_control` (credit-control) |
| Pay vendors with one SEPA file | Vendors > Payment Orders | `account_payment_sepa_credit_transfer` (bank-payment-alternative) |
| Assets and their depreciation | Accounting > Assets, Post Depreciation | `account_asset_management` (account-financial-tools) |
| Budgets | Accounting > Budgets | `account_budget_oca` (account-budgeting) |
| Balance sheet, profit and loss | Reporting | `mis_builder` (mis-builder), the reports are ours |
| General ledger, trial balance, journal ledger, open items, aged balance, VAT report | Reporting | `account_financial_report` (account-financial-reporting) |
| Fiscal years and lock dates | Accounting > Lock Dates | `account_fiscal_year`, `account_lock_date_update` (account-financial-tools) |

What this module adds itself:

- The balance sheet and the profit and loss, built on account types, so they
  work on any chart of accounts, with columns for a fiscal year that does not
  start in January. With several companies selected they add them up. The fiscal
  year is then that of the first company, and companies that keep their books in
  different currencies are refused.
- The access rights Read-only and Bookkeeper on the user form. Community has
  the groups but hides them.
- Follow-up works at once: the default reminder levels get the company's
  receivable accounts. A bank journal with an IBAN in euros gets the SEPA
  credit transfer, and a bill without a payment method uses it.
- The scheduled action that posts due depreciation is switched on, unless the books
  have depreciation waiting from before the install: then Accounting > Post
  Depreciation does it when you are ready.
- The same bank transaction again is ignored, and the import names it. It is the same when
  all that the bank wrote is: day, amount, reference, description, name, account and the
  bank's own numbers. A CAMT transaction without a reference is only ignored in the same
  statement, a row of a sheet in a later download too. An OFX transaction is the same when
  its bank id is. Two equal transactions in one file both stay. Everything else is
  booked. Is there a transaction of the same day and amount in that journal from before,
  whatever its description, then the import warns: it names a few, and says it in one
  sentence when that goes for three or more and for over half of what it booked, as when a
  period comes in as CSV first and as CAMT later. A repeat with another date or amount
  gives no warning.
- A CAMT file, or a zip of them, with several bank accounts: each statement goes to the
  journal of its own account. A statement of which the transactions do not add up to its
  closing balance is refused. A batch of which the payments have no amounts of their own
  is booked as one transaction, and the import says so. PDFs and macOS leftovers in a zip
  are skipped by name.
- CSV and Excel: a bookkeeper makes the mapping (which column is what), with a
  date format as `DD-MM-YYYY`. A sheet says nothing about the bank account, so
  with more than one bank journal the import starts from the journal on the
  dashboard.
- A file that is cut off, damaged, empty or of another kind is refused with what to do
  about it. An MT940 file is refused too: download CAMT.053 instead. A sheet is read in
  the encoding it has; a number that does not fit the separators of the mapping, or a word
  for debit or credit that the mapping does not know, is refused.
- Imported transactions are matched with what the bank's text names, as whole words.
  - Without a known contact, a transaction is booked only on our own invoice number, or
    on a structured reference with a right check number (Belgian, RF, Dutch
    betalingskenmerk), and only for exactly the open amount.
  - A contact is known by the bank account, or because somebody filled it in. One that is
    found by a name that looks like it is not known.
  - With a known contact, a number, a reference or the last four or more digits of it is
    enough for exactly the open amount, and so are several invoices that add up to the
    payment.
  - A part payment is booked only with a known contact, on our own invoice number with
    letters in it, or on our own payment reference with a check number. A part of a bill
    is a suggestion.
  - All else, and every choice between two, is left to you.
- An import of more than 200 transactions is matched in the background, by a scheduled
  action. An import that takes longer than the server allows for a page
  (`limit_time_real`, `limit_time_cpu`) is refused, with how many transactions fit.
- A credit note of a vendor goes on a payment order with the bills, and is taken off what
  the vendor gets.
- A bill is paid once. A payment order refuses a bill that is paid, or on its way to the
  bank by another order or by Register Payment, and says so again when the file is made.
  Of a partly paid bill it takes what is left.
- Follow-up passes over an invoice with No Follow-Up on it, a customer with manual
  reminders, and an invoice that is covered by registered payments not matched with the
  bank yet, with the credit notes that were paid along. Is less registered, or did less
  arrive, then it reminds of the rest. When it cannot tell which payment arrived, it does
  not remind. The run says how many invoices it passed over because of a payment. When the reminders are sent
  it looks again, and asks for what is due that day.
- Fiscal years of another length, long or short, step by fiscal year in the reports. A
  branch has the fiscal year of its parent.
- Post Depreciation, by hand or at night, leaves a locked period alone and puts an
  activity on the journal of the assets. Posted from the asset itself, the entry goes on
  the first open day.
- A bill for a machine makes its asset however it is posted: with the button, from the
  list, or on its date. A credit note for the whole bill takes a draft asset away.
- Assets belong to their company. A user with the access right Invoicing reads them, and
  still posts the bill that makes one.
- Budgets are read by accounting users only.
- The button Bank Fees books on the account for bank fees, charges or costs, when the
  chart has one. Community takes the first expense account, on the Dutch chart Gross
  wages.
- One set of names: Follow-up instead of Credit Control.

Closing a year needs no closing entry: the balance sheet shows the result of
earlier years on its own line. Book the allocation of the result as a journal
entry, and set the lock dates. That menu is for the access right Accounting:
Administrator, which needs no right on Settings.

**Opening balances and reminders.** Community marks every item of a journal entry as No
Follow-Up, also an open invoice that came in with the opening balance. That is kept: an
entry has no invoice to send along, and often no due date either. To remind for one, untick
No Follow-Up on the item (Journal Items, optional column). Open invoices brought in as
invoices are reminded like any other.

An upgrade leaves the two reports as you changed them, and does not bring back one you
deleted.

`pan_accounting_prepare` comes along by itself. It is there for a database where a
payment method was once removed from a bank journal: OCA's payment module does not
install there.

Worked around here, to report to the OCA:

| Module | What was wrong |
|---|---|
| `mis_builder` | A branch (a company with a parent) got an empty report. A column over a fiscal year's end left out part of the earlier results. The journal items behind a figure did not add up to it. "Last fiscal year" stepped by calendar years |
| `account_fiscal_year` | Read-only and invoicing users got an error on the reports, and a branch did not see its parent's fiscal years |
| `account_financial_report` | The trial balance of a branch had no opening balances, and its open items were empty. The VAT report left out taxes without a tag. The ledgers asked for both dates |
| `account_budget_oca` | A budget on an analytic account outside the first plan stayed at zero, and drafts showed in the details |
| `account_statement_import_sheet_file` | With dot for thousands, 1234.56 became 123456. A file with the newest transaction first got the wrong opening and closing balance. A UTF-8 file with one € in it was read as Windows-1252. "(12,00)" became plus 12. Without a thousands separator 1234.56 became 123456, and 1234.5 in an Excel cell 12345. The column names were read as a transaction. The columns Debit and Credit had their names the wrong way round for a bank statement |
| `account_statement_import_camt` | With two bank accounts in one file, everything went to the last one. A batch of which the payments have no amounts was booked once per payment, for the whole amount each. Of half a file it booked the half |
| `account_statement_import_file` | The key against double imports held the statement's name and a translated text, so another download or another language booked the same transactions again |
| `account_payment_batch_oca` | Add to Payment Order took a bill that was already in payment, was not on a bill without a payment method, and put our own bank account on a vendor's credit note. It also paid a bill that was back in draft or cancelled, and the first vendor of a bill that got another one |
| `account_credit_control` | It ignored No Follow-Up, customers with manual reminders and payments not matched yet. A reminder asked for the amount of the day it was made, not of the day it was sent. A reminder also went out for an invoice that was back in draft |
| `account_asset_management` | Depreciation of a locked period moved to the first open day without a word. A bill posted from the list made no asset, and a credit note left the draft one. With pro rata the first month from the 1st was another amount than the others. Removing an asset left its salvage value on the asset account, and could be done twice. Delete/Reverse Move failed on a draft, with the audit trail, and in the dialog itself |
| `account_reconcile_oca` | A customer who pays more than the invoice: Reconcile stayed grey. Dropping an invoice in a foreign currency left its exchange difference behind. A text like "1" paid the invoice with that digit in its number. An invoice paid twice in one file stopped the import. Rules for amounts between two values, and for a percentage of the bank line, booked the wrong amount. A call to Reconcile with nothing to match said nothing; it is refused now, and `pan_book_on_account(account_id, label)` books a line on an account |
| `account_payment_base_oca` | Not installable once a used payment method had lost its journal |

Repositories and commits: `tools/oca.txt`. No Python packages beyond Odoo's own
are needed.

## More modules

Each is small and needs `pan_accounting`. A new install brings Loans, Automatic Transfers,
Fiscal Categories and the statements along. Install `pan_accounting_deferral` and
`pan_accounting_bank_sync` yourself, and after an update of an older install all of them.
What Enterprise does and what is here, line by
line: [docs/PARITY.md](docs/PARITY.md).

| Module | Job | Menu |
|---|---|---|
| `pan_accounting_deferral` | A start and an end date on an invoice or bill line: the amount is spread over the months, by days or by full months. At posting, or once a month in one entry | Reporting > Deferred Revenue and Expenses; settings |
| `pan_accounting_loan` | A loan with its schedule (equal payments, equal principal, or all at the end), an entry per payment, and the part due within a year on its own account. The bank payment is matched with it. Early repayment | Accounting > Loans |
| `pan_accounting_transfer` | Moves what is booked on accounts to other accounts, by percentage, every month, quarter or year | Accounting > Automatic Transfers |
| `pan_accounting_fiscal_category` | Which part of the costs is not deductible, with percentages from a date | Reporting, Configuration > Fiscal Categories |
| `pan_accounting_statements` | Cash flow statement and executive summary | Reporting |
| `pan_accounting_bank_sync` | Transactions straight from the bank, through Ponto or GoCardless | Connect, on the dashboard |

Good to know:

- **Bank connections** need an account at Ponto (paid, from Isabel Group). GoCardless takes
  no new customers for bank data. Only an accounting administrator sees the secret. A bank
  that fails shows on the dashboard, and gives a to-do after a day. The opening balance of
  the bank is entered by hand.
- **Loans** are in the currency of the company, and only for money that is borrowed. Interest
  is booked at each payment, so for a year that ends between two payments the interest up
  to that day is an entry by hand.
- **The cash flow statement** goes by account type. A tag Operating, Investing or Financing
  Activities on an account goes before its type. A loan puts the tag Financing on its
  short-term account, unless that has one of the three.
- **A deferral cutoff** can be generated again for the same month: it books only what
  changed. When a bill of that month comes late, the cutoff gets a to-do.
- **Transfers**: use one for each account. Of an account that two of them move, or of a
  circle, the second one does not start.
- **Locked periods** stay as they are: entries go on the first open day.

## Not there yet

- SEPA direct debit (collecting from customers) and its mandates. OCA has it
  for 19.0 (`account_payment_sepa_direct_debit`); it is not part of this set.
- Tax returns outside the Netherlands; the VAT report shows the amounts.
- Unrealized currency gains and losses at the end of a period.
- Reading bills with OCR, and cheque printing beyond Community's own.
- Pausing an asset, and changing its value while it runs.
- Budget amounts beside the actuals in the profit and loss.

# Dutch Bookkeeping for Odoo Community (`pan_l10n_nl_books`)

Keep the books of a Dutch company in Odoo 19 Community instead of Exact:
the VAT return (btw-aangifte, rubrieken 1a to 5g), the ICP declaration
(opgaaf intracommunautaire prestaties) and the XAF audit file, plus a general
ledger and a trial balance. Everything sits under Reporting > Netherlands.

> **To be checked by an accountant.** Nothing in this repository has been
> reviewed by an accountant yet. Do not file a return with it until one has
> signed off a release (see "Open fiscal questions").

## What it does

- **VAT return.** Pick a period, press Update: every rubriek with its turnover
  and VAT, from the Dutch tax tags Odoo's own `l10n_nl` chart puts on each
  journal item. Next to the exact amounts, the amounts to type into Mijn
  Belastingdienst Zakelijk, in whole euros. Post locks the entries in the
  period; Reset to draft unlocks them.
- **ICP declaration.** A tab on the same return: per EU customer the VAT
  number and the goods, services and simplified ABC supplies of the period,
  with the date the declaration is due.
- **Before you file.** A list on the return, on its PDF and in its Excel file, of what to
  look at first: ICP lines that do not add up to rubriek 3b, an EU customer without a VAT
  number, a customer outside the EU, VAT on a tax with no Dutch rubriek, and an amount in
  5d to 5f. Invoices and bills in draft are named. So are sales without any tax (an exempt
  sale has the tax 0% Exempt) and bills without any tax from abroad or from a vendor who
  charges VAT on other bills; other costs without VAT are not. Nothing is added to the
  return for them. An entry with a Dutch rubriek but no tax is not counted: the list gives
  the rubriek and the amount to add. When entries changed after Update, Post asks for
  another Update. Entries from an earlier period that are on no return are
  named too, however old. That looks back to the first return posted here: history from
  before it was reported elsewhere and gives no warning, unless it was entered after that
  return was posted. So post the first return here, also when the year started in another
  program. Post and Finalize ask first while something is open.
- **Compare with Odoo.** A tab on the return: per rubriek our amount next to
  the one Odoo's own Dutch tax report gives for the same company and period,
  and the difference. For running the module in shadow before anyone files
  with it; see [docs/shadow-run.md](docs/shadow-run.md). In Community this
  module evaluates Odoo's report definition itself; with Enterprise's
  `account_reports` installed, Odoo's engine computes it.
- **Taxes by the official rules.** Odoo's Dutch taxes, corrected where they fill the
  wrong rubriek: see "The taxes" below.
- **Invoices.** A reverse-charge invoice, and an invoice for a service or an ABC supply in
  the EU, says "Btw verlegd / VAT reverse-charged". These invoices, and goods to the EU at
  0%, need the VAT number of the customer. Without one, Confirm asks first: you can go on,
  for a number that is applied for, or a new car sold to a private person. An invoice that
  is posted without a person (a paid web order, a cron, an import) waits in draft with an
  activity, and the rest goes on. A credit note needs no number.
- **XAF audit file.** XML Auditfile Financieel 4.0 or 3.2, validated against the
  official schema on export, for the accountant or the Belastingdienst. From 1 January
  2027 the Belastingdienst [takes 4.0 only](https://odb.belastingdienst.nl/belangrijke-update-uitfasering-oude-auditfiles-financieel-xaf-per-01-01-2027/).
- **General ledger and trial balance**, from OCA's `account_financial_report`.

## What the OCA covered, and what this repository adds

| Piece | Source | Notes |
|---|---|---|
| VAT return screen, rubrieken 1a to 5g, posting and locking | OCA `l10n_nl_tax_statement` 19.0 (AGPL-3) | Dependency, unchanged |
| General ledger, trial balance, aged balance | OCA `account_financial_report` 19.0 (AGPL-3) | Dependency, unchanged; needs `date_range` (OCA/server-ux) and `report_xlsx` (OCA/reporting-engine) |
| XAF audit file | OCA `l10n_nl_xaf_auditfile_export` 18.0 (AGPL-3) | **No 19.0 port upstream.** Ported here in `l10n_nl_xaf_auditfile_export/`, OCA licence and authors kept. Changed for 19.0: the QWeb streaming renderer (`_render_iterall`), `PREFETCH_MAX` from `odoo.tools.constants`, and subsections of an invoice, new in 19.0, are left out as sections are. Fixed: archived accounts, taxes and contacts with entries are on the lists, and a branch exports the accounts, codes, taxes and journals of its parent. The OCA tests pass, test_09 with another expectation: an opening balance has to balance. Version 4.0 is new here, from the [specification](https://odb.belastingdienst.nl/documentatie/xml-auditfile-financieel-xaf-4-0-3/). Also fixed: the opening balance left out the result of earlier years. Meant to go back upstream as the 19.0 migration |
| ICP declaration | OCA `l10n_nl_tax_statement_icp` 18.0 has one, **no 19.0 port** | Built here instead (LGPL-3). OCA's splits goods from services by product type and tax name; Odoo 19's `l10n_nl` already tags rubriek 3b as `3bg` goods, `3bs` services and `3bt` ABC, so this one reads those tags |
| Whole euros, ICP deadline, checks before filing, menu | Not in the OCA | Built here (LGPL-3) |
| Fix: Reset to draft left entries linked | Bug in OCA `l10n_nl_tax_statement` 19.0.1.1.0 | Its `reset()` clears the link on journal items with SQL but not on the entries, so the next Update found nothing. Worked around in `pan_l10n_nl_books`; to report upstream |
| Fix: the sign of turnover | Bug in OCA `l10n_nl_tax_statement` | Turnover got the sign of its VAT, so a correction of the VAT, or credit notes in a rubriek without VAT, could turn it around. Now as in Odoo's own report |

Not here and not in the OCA for 19.0: filing straight to the Belastingdienst
(SBR/Digipoort), the KOR, OSS returns, the RGS chart mapping, and
`l10n_nl_tax_statement_date_range`.

## Where each rule comes from

The rules are in `pan_l10n_nl_books/models/filing.py`, each with its quote:

- [BTW] *Toelichting bij de btw-aangifte (omzetbelasting) 2026, voor
  ondernemers in Nederland*, Belastingdienst, October 2026
  ([pdf](https://download.belastingdienst.nl/belastingdienst/docs/toelichting_bij_btw_aangifte_ob0731t63fd.pdf)).
- [ICP] *Toelichting bij de opgaaf intracommunautaire prestaties (ICP) 2026,
  voor ondernemers in Nederland*, Belastingdienst, June 2026
  ([pdf](https://download.belastingdienst.nl/belastingdienst/docs/toelichting-digitale-opgaaf-intracomm-pres-ob1291t62fd.pdf)).
- The mapping of taxes to rubrieken is Odoo's own `l10n_nl` (LGPL-3,
  `data/account_tax_report_data.xml` and `data/template/account.tax-nl.csv`), with the
  corrections in `pan_l10n_nl_books/data/template/account.tax-nl.csv`.
- [OB] [Wet op de omzetbelasting 1968](https://wetten.overheid.nl/BWBR0002629).

| Rule | Source |
|---|---|
| Amounts on the return in whole euros, "in uw voordeel" | [BTW] "Bedragen afronden" |
| 5a and 5c are sums; the Belastingdienst program adds them up | [BTW] "Totaal te betalen of terug te vragen" |
| ICP total equals rubriek 3b of the same period | [ICP] "3 Gegevens ICP", Let op |
| ICP needs the customer's valid VAT number from another EU country | [BTW] question 3b, [ICP] "0%-tarief bij intracommunautaire leveringen" |
| Northern Ireland (XI) counts as EU for goods | [ICP] "Zakendoen met het Verenigd Koninkrijk" |
| ICP due within one month after the period | [ICP] "Uiterste inzenddatum" |
| Exempt sales are not on the return | [BTW] 1e, "Let op"; [OB] article 11 |
| 3a is for goods only; a service taxed outside the EU is not on the return | [BTW] 3a |
| "Btw verlegd" and the customer's VAT number on the invoice | [OB] article 35a |
| VAT on import on the return (4a) needs an article 23 permit | [OB] article 23, [BTW] 4a |
| Services on Dutch real estate from the EU are at 2a, not 4b | [BTW] 4b |

## The taxes

| What | Tax | Rubriek | Odoo's own |
|---|---|---|---|
| Exempt sale | 0% Exempt (new), chosen by hand or on the product | none | no such tax; 0% fills 1e |
| Service to a business outside the EU | 0% EX S (new) | none | 3a |
| Goods at 9%, or at another rate, sold outside the EU | 0% EX | 3a | Dutch VAT |
| Service at another rate to a business in the EU | 0% EX EU S | 3b | Dutch VAT |
| Reverse charge at 9%, bought in the Netherlands | 9% R (new) | 2a, 5b | none |
| Reverse charge at 21%, bought in the Netherlands, on services | 21% R | 2a, 5b | only from the tax for goods |
| Service on Dutch real estate, bought in the EU | 21% or 9% R Real Estate (new), chosen by hand | 2a, 5b | 4b |
| Credit note at another rate (21% ST O) | the tax of the invoice | 1a | 1c |
| Goods from outside the EU, without an article 23 permit | 0% Import (new) on the vendor's bill, Customs VAT (new) on that of customs or the carrier | 5b | 4a, 5b |
| Goods from outside the EU, with the permit | 21% or 9% EX O EU | 4a, 5b | the same |
| Service from outside the EU | 21% or 9% EX O EU S | 4a, 5b | the same rubrieken |

**Article 23 Permit** is a setting of the company (Settings > Invoicing > Taxes), off for a
new company. Customs VAT: enter the amount of the VAT as the price of the line; the whole
line is VAT.

**Goods or service**: across the border, a product of type Service gets the tax for
services (with an S), also when it has the default tax of the company, which is for goods.
This goes for invoices, bills, sales orders and purchase orders. Delivery and discounts on a
sales order follow the goods. At home nothing changes, a tax chosen by hand on the line
stays, and a product of another type keeps what its own tax says. A line without a product
has the tax of its account, or none. So choose the tax for a service there: the return
warns about 0% Import without a product as long as there is no Customs VAT in the period. Point of Sale and blanket orders do not look at the type.

**Small businesses scheme (KOR)**: no module support. With 0% Exempt on the products the
turnover is on no rubriek, but its legal note names article 11. Change that on the tax to
"Vrijgesteld van btw, artikel 25 Wet OB".

**E-invoice**: a service outside the EU has category G there, as Odoo gives it, and not O
("outside scope"): an invoice with O can have no other category beside it, nor the VAT
number of the seller.

**Restrictive Audit Trail**, a setting of Odoo, is on for a new Dutch company. A posted entry
can then not be deleted, nor its PDF, nor the log of what was changed. It does not keep an
e-invoice (XML) or a photo (JPG, PNG) that came with a bill, or a draft that was never
posted, and an entry can still be reset to draft and changed: the log says so. An administrator can switch it off. It
is not the lock of a period: that is Post on the return, and the lock dates.

`pan_l10n_nl_books_pos` installs by itself where Dutch Bookkeeping and Point of Sale both
are. A sale with an invoice that waits for the customer's VAT number then does not keep
the register open: the invoice stays in draft with its to-do.

**In a database that has the Dutch chart already**, installing this module or upgrading to
19.0.1.6.0 does this once, per company with that chart:

- It adds the new taxes, and corrects a tax that is still as Odoo made it. A tax with other
  grids, another legal note or other replaced taxes than Odoo gave it stays, and so does a
  fiscal position where another tax does the same job.
- Entries, posted returns and drafts keep their taxes and grids, so the return of a quarter
  without new entries stays the same. A new credit note at another rate is in 1a, also for
  an old invoice.
- With entries in the books, goods from outside the EU stay at 4a (Article 23 Permit is on)
  and Restrictive Audit Trail stays as it was. Without entries they are as in a new company.
- The accounting administrator gets one activity, on the sales journal, that names what was
  left: the permit to check, the taxes that somebody changed, an account that is no longer
  there, and the audit trail. When nobody has that role in the company, the log says so.
- A missing VAT number is asked for as said above, also on an invoice that was a draft.
- Drafts keep their taxes until their product or fiscal position changes; new lines follow
  the type of the product.
- Other companies, and branches, which use the taxes of their parent, are not touched.

## Defaults we took

- Whole euros "in your favour": VAT owed (1a to 4b) rounds down, VAT deducted
  (5b) rounds up, turnover rounds half up. 5a and 5c are summed from the
  rounded rubrieken.
- The ICP keeps cents, because its total has to match 3b and the Toelichting
  ICP says nothing about rounding.
- The ICP takes the same journal items as the return (invoice date on the
  invoice basis). The Belastingdienst wants services in the period they were
  performed, goods by invoice date; Odoo cannot tell the first.
- The customer on an ICP line is the commercial partner of the journal item;
  the VAT number is that partner's.
- Rubriek 3b with a tag other than `3bg`, `3bs` or `3bt` counts as goods.
- Checks warn; they do not stop Post.
- No article 23 permit, until somebody says there is one.
- Everybody outside the EU is a business: a service to a private person there is often
  taxed in the Netherlands, so pick 21% by hand.

## Open fiscal questions (for the accountant)

1. Is the whole-euro rounding above what "in uw voordeel" allows, also for
   negative amounts and for turnover?
2. Rubrieken 5d, 5e and 5f: the 2026 Toelichting does not explain them, OCA
   still has them, and OCA's "5g" is 5c + 5d while Odoo's tax report computes
   5c - 5d - 5e - 5f. Which is right, and should 5d (the old KOR reduction)
   still exist? OCA also counts 5d to 5f with the opposite sign of Odoo's
   report (`tests/test_compare.py`, `test_5g_differs`).
3. Odoo's `3bt` tax (0% EX EU T) is the simplified ABC scheme of article 141 of the
   Directive, so it goes at ICP question 3b. The bill of the first party is at 4b and 5b,
   while the scheme leaves it out: is that a problem?
4. Services in the period performed: is the invoice date good enough for our
   customers, or do we need a performance date?
5. The taxes in "The taxes" above: is each one right, and is the text for an exempt sale
   ("Vrijgesteld van btw, artikel 11 Wet OB 1968") enough without the letter of the
   exemption? Is VAT on purchases for exempt sales left out by hand good enough?
6. Monthly ICP when goods exceed EUR 50,000 a quarter ([ICP] "Opgaaf ICP per
   kwartaal"): the return does not warn about it yet.
7. Is the XAF 4.0 file as exported accepted by the accountant's software
   (OCA notes Unit4 wants `docRef` of at most 35 characters)?

## Licence

`pan_accounting` and `pan_l10n_nl_books` are LGPL-3. They depend on AGPL-3 OCA modules, and
`l10n_nl_xaf_auditfile_export/`, `l10n_be_vat_reports/` and `account_statement_import_coda/`
here are AGPL-3 (OCA's). The last one uses `pycoda`, GPL-3 or later. A database running
them together runs AGPL code; whether the store may offer the bundle as is
is a question for whoever decides licensing. Odoo Enterprise's code was not
used.

## Tests

```bash
tools/ci_test.sh          # Docker: odoo:19.0 + postgres:16, OCA at tools/oca.txt
ODOO_SRC=~/odoo ODOO_PYTHON=~/venv/bin/python OCA_DIR=~/oca19 tools/ci_test.sh   # a local Odoo
ruff check . && ruff format --check .
```

`pan_accounting`'s tests walk a month as a user with the right Bookkeeper: a CAMT, an
OFX and a CSV file in and matched, reminders, a SEPA file, an asset from its bill to its
posted depreciation, a budget and the lock dates. `test_reports.py` compares the balance
sheet with sums from SQL: a fiscal year from July, results of earlier years with and
without an allocation, two companies and a branch. `test_camt.py`, `test_paid_once.py`,
`test_fiscal_years.py` and `test_depreciation.py` cover the bank files, double payments
and reminders, long and short years, and locked periods and rights.

`pan_l10n_nl_books`'s test books a quarter on Odoo's real Dutch chart (sales at 21% and 9%, a
credit note, goods and services to EU customers, a Dutch bill and an intra-EU
purchase, and one invoice outside the period) and checks every rubriek, the
whole-euro amounts, the ICP lines, the checks and an XAF export of the same
entries. `tests/test_compare.py` books a period (21%, 9%, a credit note, EU
goods and services, a reverse-charge and a non-EU purchase) and checks that
Compare with Odoo finds every rubriek equal, that it shows 5d, 5e and 5g apart
once they carry an amount, and that it writes no journal entry. The OCA commits CI installs are pinned in `tools/oca.txt`.

Written by Rutger's AI agent (Pantalytics), not reviewed by a human.
