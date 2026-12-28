# Open Accounting

Apps for Odoo 19 Community, one on top of the other:

- **Accounting** (`pan_accounting`): what a bookkeeper needs besides
  Community's invoices and journal entries, for any country.
- **Dutch Bookkeeping** (`pan_l10n_nl_books`): VAT return, ICP declaration and
  XAF audit file for a Dutch company. It installs with or without the first.
- **Belgian Bookkeeping** (`pan_l10n_be_books`): VAT return with its closing entry and
  Intervat file, and the intra-Community and annual client listings.
  It installs with or without the others. See [docs/BELGIUM.md](docs/BELGIUM.md), also for
  what is not proven yet.
- **CODA** (`account_statement_import_coda` from the OCA, with `pan_l10n_be_coda` for the
  import screen of `pan_accounting`): bank files of Belgian banks. Needs the Python library
  in `requirements.txt`; the other apps do without.
- **Small modules** for one job each: the table below.

# Install

1. Odoo 19 Community, with PostgreSQL. No Enterprise addons in the path.
2. The 15 OCA repositories of [tools/oca.txt](tools/oca.txt), next to this one, at the commits there:

   ```bash
   grep -v '^#' tools/oca.txt | while read -r repo branch commit; do
     git clone --branch "$branch" "https://github.com/OCA/$repo.git" "../oca/$repo"
     git -C "../oca/$repo" checkout "$commit"
   done
   ```

3. In `addons_path`: Odoo's own addons, each folder in `../oca`, and this folder. Restart Odoo.
4. Only for CODA: `pip install -r requirements.txt`, for the Python that runs Odoo (with
   `--break-system-packages` for the one of Debian or Ubuntu).
5. In a new database, first set the country of the company (Settings > Users & Companies > Companies): the
   chart of accounts follows it. Then Apps > Update Apps List, as administrator in developer mode.

| Company | Install first | Then, when needed |
|---|---|---|
| Dutch | `pan_accounting`, `pan_l10n_nl_books` | `pan_accounting_tax_closing` (closing entry of the return), `pan_l10n_nl_kor`, `pan_l10n_nl_vat_group`, `pan_l10n_nl_intrastat` |
| Belgian | `pan_accounting`, `pan_l10n_be_books` | `account_statement_import_coda` |
| Another | Odoo's module for that country (`l10n_de` and so on), `pan_accounting` | `pan_accounting_tax_closing` |

For all of them: `pan_accounting_year_end`, and what the table below calls "apart".

Give the access rights on the user (Settings > Users & Companies > Users):

- **Accounting: Bookkeeper** for who does the books, **Read-only** for an accountant who looks,
  **Invoicing** for who only makes invoices.
- **Accounting: Administrator** for who closes and opens periods, sets lock dates, and sets up accounts.
- **Bank: Validate bank account** for who may trust the bank account of a vendor. Without that trust
  nothing is paid to it. Give it to somebody else than who enters the bills.

# Which module does what

Menus are inside the app Accounting; Settings is Configuration > Settings there, for administrators. What
is Dutch or Belgian only shows when a selected company files there, or still has returns there. With both
selected the name has the country: VAT Returns (BE). The modules need `pan_accounting`, or what the table says.
"By itself": a new install brings it along. The others you install yourself, and after an update
of an older install all of them.

| Module | Job | Menu | Comes |
|---|---|---|---|
| **Bank and payments** | | | |
| `pan_accounting_bank_sync` | Transactions straight from the bank, through Ponto or GoCardless | Connect, on the dashboard | apart |
| `pan_accounting_direct_debit` | Collect from customers with SEPA direct debit: mandates, notice, file, returned collections | Customers > Direct Debits | apart |
| `pan_accounting_netting` | Net what a customer owes with what you owe the same company | Review > Control > Journal Items, Actions | apart |
| `pan_accounting_loan` | A loan with its schedule, an entry per payment, and the part due within a year on its own account | Accounting > Management > Loans | by itself |
| **Customers and vendors** | | | |
| `pan_accounting_partner_statement` | Customer statements by email, and a partner ledger | Customers > Customer Statements | apart |
| `pan_accounting_three_way_match` | Pay a bill only for what was ordered and came in | Purchase > Configuration > Settings | apart |
| `pan_accounting_deferral` | Spread an invoice or bill line over the months between two dates | Reporting > Management > Deferred Revenue and Expenses | apart |
| **Assets and budgets** | | | |
| `pan_accounting_asset_change` | Pause an asset that runs, or change its value or its end | Accounting > Management > Assets, Modify | apart |
| `pan_accounting_budget_analytic` | Budgets per project, department or any analytic account | Accounting > Management > Analytic Budgets | apart |
| `pan_accounting_budget_purchase` | Counts purchase orders in those budgets | Budget, on a purchase order | with the one above and Purchase |
| `pan_accounting_budget_financial` | Budgets per account, next to the profit and loss | Accounting > Management > Financial Budgets | apart |
| **Period and reports** | | | |
| `pan_accounting_transfer` | Move what is booked on accounts to other accounts, by percentage, every month, quarter or year | Accounting > Management > Automatic Transfers | by itself |
| `pan_accounting_currency_revaluation` | Unrealized currency gains and losses at the end of a period | Reporting > Management > Unrealized Currency Gains/Losses | apart |
| `pan_accounting_statements` | Cash flow statement and executive summary | Reporting > Statement Reports | by itself |
| `pan_accounting_consolidation` | Balance sheet and profit and loss of companies with different currencies in one | Reporting > Statement Reports > Consolidated Reports | apart |
| `pan_accounting_fiscal_category` | Which part of the costs is not deductible, with percentages from a date | Reporting > Management > Fiscal Categories | by itself |
| `pan_accounting_year_end` | Closing checklist, tax returns that are due, year-end file for the accountant | Accounting > Closing > Closing Checklist | apart |
| **Tax, any country** | | | |
| `pan_accounting_tax_closing` | Closing entry of a VAT period, for a country without a return here | Reporting > Taxes & Fiscal > Tax Closings | apart |
| `pan_accounting_oss` | Quarterly One Stop Shop return (Union scheme) | Reporting > Taxes & Fiscal > OSS Returns | apart |
| `pan_accounting_intrastat` | Goods to and from other EU countries. Brings Sales, Purchase and Inventory | Reporting > Taxes & Fiscal > Intrastat Declarations | apart |
| **Netherlands** (need `pan_l10n_nl_books`, but for Intrastat) | | | |
| `pan_l10n_nl_tax_closing` | Books what is to be paid when the VAT return is posted | on the VAT return | with `pan_accounting_tax_closing` |
| `pan_l10n_nl_vat_group` | One VAT return for several companies (fiscale eenheid) | Reporting > Taxes & Fiscal > VAT Groups | apart |
| `pan_l10n_nl_kor` | The small businesses scheme (KOR) | Reporting > Taxes & Fiscal > Small Businesses Scheme (KOR) | apart |
| `pan_l10n_nl_intrastat` | File for the CBS, comparison with 3b and 4b. Needs `pan_accounting_intrastat` | Reporting > Taxes & Fiscal > Intrastat Declarations | apart |

More documents: what Enterprise does and what is here, line by line
([PARITY](docs/PARITY.md)); what was tested and how ([SCENARIOS](docs/SCENARIOS.md)); moving from
Enterprise ([MIGRATE](docs/MIGRATE.md)); our Dutch return next to Odoo's
([shadow-run](docs/shadow-run.md)); a return for another country
([COUNTRY-RETURNS](docs/COUNTRY-RETURNS.md)).

# Accounting (`pan_accounting`)

One install brings the OCA modules below, puts them in one Accounting menu and
sets them up, so a user with the access right **Accounting: Bookkeeper** can
work through a month:

| Work | Menu | Module (OCA, 19.0) |
|---|---|---|
| Import a bank statement: CAMT.053, OFX, CSV and Excel | Accounting > Transactions > Import Bank Statement | `account_statement_import_camt`, `_ofx`, `_sheet_file` (bank-statement-import); QIF is ours |
| Match it with invoices and bills | Accounting > Transactions > Bank Transactions, Reconcile | `account_reconcile_oca` (account-reconcile) |
| Remind customers who pay late | Follow-up | `account_credit_control` (credit-control) |
| Pay vendors with one SEPA file | Vendors > Payment Orders | `account_payment_sepa_credit_transfer` (bank-payment-alternative) |
| Assets and their depreciation | Accounting > Management > Assets; Closing > Post Depreciation | `account_asset_management` (account-financial-tools) |
| Budgets | Accounting > Management > Budgets | `account_budget_oca` (account-budgeting) |
| Balance sheet, profit and loss | Reporting > Statement Reports | `mis_builder` (mis-builder), the reports are ours |
| General ledger, trial balance, journal ledger | Reporting > Ledgers | `account_financial_report` (account-financial-reporting) |
| Open items, aged balance | Reporting > Partner Reports | the same |
| VAT report | Reporting > Taxes & Fiscal | the same |
| Fiscal years, lock dates, and exceptions to them for a person and a time | Accounting > Closing > Lock Dates | `account_fiscal_year`, `account_lock_date_update` (account-financial-tools) |

What this module adds itself:

**Bank files**

- In the background only numbers and references match. On the reconcile screen a payment that
  names no bill gets the one open item of the same contact and amount as a proposal. One that
  fits nothing is marked On Account, and Reconcile asks first.
- A file that is no bank statement is refused, with the formats to download.
- A file goes to the bank journal with exactly its account number (the IBAN, or the whole
  national number), in its currency, in the current company. A branch uses the journals of its
  parent too, for who has access to that parent. When the number is on more than one journal,
  start from the card of the right one on the dashboard.
- A file without an account number goes to the journal of the card it was started from. From
  the menu it is refused. One statement without a number between others that have one: the
  whole file is refused.
- A CSV or Excel sheet says nothing about the bank account, so its import always starts from
  the journal on the dashboard, also when there is only one bank journal. A bookkeeper makes
  the mapping (which column is what), with a date format as `DD-MM-YYYY`. A number or a word
  for debit or credit that does not fit the mapping is refused.
- A QIF file names no account and no currency either: start from the card. The order of day
  and month is decided once for the whole file: a number above 12, else `-` or `.` means day
  first, else the date format of your language.
- A CAMT file, or a zip of them, with several bank accounts: each statement goes to the
  journal of its own account. A statement of which the transactions do not add up to its
  closing balance is refused. A batch of which the payments have no amounts of their own
  is booked as one transaction, and the import says so.
- A file that is cut off, damaged, empty or of another kind is refused with what to do
  about it. An MT940 file is refused too: download CAMT.053 instead.
- An import of more than 200 transactions is matched in the background. One that takes longer
  than the server allows for a page is refused, with how many transactions fit.

**The same transaction twice**

- The same bank transaction again is ignored, and the import names it. It is the same when
  all that the bank wrote is: day, amount, reference, description, name, account and the
  bank's own numbers. A CAMT transaction without a reference is only ignored in the same
  statement, a row of a sheet in a later download too. An OFX transaction is the same when
  its bank id is. Two equal transactions in one file both stay.
- Is there a transaction of the same day and amount in that journal from before, then the
  new one is booked, and the import warns. A repeat with another date or amount gives no
  warning.
- **Possible Duplicates**, in the menu of the bank card, shows pairs with the same account, day
  and amount, and the same text, contact or account number. Deleting one follows Odoo's rules.
- **Missing Before**, in the list of statements, is the amount that is missing between a
  statement and the one before it.

**Matching.** Imported transactions are matched with what the bank's text names, as whole words.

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

**Paying vendors**

- A bank journal with an IBAN in euros gets the SEPA credit transfer, and a bill without a
  payment method uses it. A credit note goes on a payment order with the bills, and is taken
  off what the vendor gets.
- A bill is paid once. A payment order refuses a bill that is paid, or on its way to the
  bank by another order or by Register Payment, and says so again when the file is made.
  Of a partly paid bill it takes what is left.
- A bill that changes while it is on an order (amount, credit note, bank account) is named on
  the order with both amounts. Confirm and the file are refused until you press Take Open
  Amounts, or type the amount of the line. A confirmed order goes back to draft with that button.
- An order moves only from the status it is in: Draft, Confirmed, File Generated, File Uploaded.
  A second click on an old screen makes no second file. After a refusal by the bank: Cancel,
  Reset to Draft, Confirm. An order that is matched with the bank statement cannot be cancelled.

**Follow-up**

- It works at once: the default reminder levels get the company's receivable accounts.
- It passes over an invoice with No Follow-Up on it, a customer with manual reminders, and an
  invoice that is covered by registered payments not matched with the bank yet. Is less
  registered, or did less arrive, then it reminds of the rest. When it cannot tell which
  payment arrived, it does not remind. When the reminders are sent it looks again, and asks for
  what is due that day.
- A reminder counts when its email went out, or its letter was printed. An email that failed,
  was cancelled or came back is Failed, with the reason, and its invoice stays at its level. The
  next run does not make it again. Send Failed Again sends it once.
- **Opening balances.** Community marks every item of a journal entry as No Follow-Up, also an
  open invoice that came in with the opening balance. To remind for one, untick No Follow-Up on
  the item (Review > Control > Journal Items, optional column). Open invoices brought in as invoices are reminded
  like any other.

**Assets, reports and closing**

- The first asset needs an asset profile: a bookkeeper makes it from the empty list.
- The balance sheet and the profit and loss are built on account types, so they work on any
  chart of accounts, with columns for a fiscal year that does not start in January. With several
  companies selected they add them up, by the fiscal year of the first one. Companies that keep
  their books in different currencies are refused: that is for `pan_accounting_consolidation`.
- Closing a year needs no closing entry: the balance sheet shows the result of earlier years on
  its own line. Book the allocation of the result as a journal entry, and set the lock dates.
  Lock Dates is for the access right Accounting: Administrator.
- **Add Exception**, on Lock Dates: which lock date, one user or everybody, for how long, and
  why. The exceptions in force are listed there, with Revoke. The hard lock date has none.
- A bill for a machine makes its asset however it is posted. A credit note for the whole bill
  takes a draft asset away. A branch may use the asset profile and journal of its parent; the
  entries are those of the branch.
- The scheduled action that posts due depreciation is switched on, unless the books have
  depreciation waiting from before the install: then Accounting > Closing > Post Depreciation does it when
  you are ready. A locked period is left alone, with an activity on the journal of the assets.
  Posted from the asset itself, the entry goes on the first open day.
- Fiscal years of another length, long or short, step by fiscal year in the reports. A branch has
  the fiscal year of its parent.
- The access rights Read-only and Bookkeeper are on the user form. Community has the groups but
  hides them. Budgets are read by accounting users only.
- An upgrade leaves the two reports as you changed them, and does not bring back one you deleted.

`pan_accounting_prepare` comes along by itself. It is there for a database where a
payment method was once removed from a bank journal: OCA's payment module does not
install there.

**Currency rates** are not fetched by Community. OCA's `currency_rate_update` gets those of the
European Central Bank every day. Install it apart; a system administrator then sets up a provider in
Configuration > Accounting > Currency Rates Providers. Until then type the rates.

## Good to know per module

**Bank connections** (`pan_accounting_bank_sync`)

- They need an account at Ponto (paid). GoCardless takes no new customers for
  bank data. Tested with a fake bank only.
- Only an accounting administrator sees the secret. A bank that fails shows on the dashboard, and
  gives a to-do after a day. The opening balance of the bank is entered by hand.

**Direct debit** (`pan_accounting_direct_debit`)

- A bank journal with an IBAN in euros gets the method. Fill in the creditor identifier in
  Settings first: without it an order cannot be confirmed.
- A mandate that is validated sets direct debit on the customer, unless another method is there.
  It expires 36 months after its last collection, or after its signature when there was none.
- The collection date is the due date, or the first day the bank can do it: 14 days after the
  invoice date and 2 bank days ahead. Both numbers are on the payment method.
- The invoice says when, how much and from which account is collected. That is the notice the
  rules ask for, so send the invoice in time.
- The bank's one amount is matched by the name of the lot or the order. Without a name it is
  proposed, not booked.
- A returned collection in a CAMT.053 file books itself: the invoice is open again and the bank's
  fee is on Bank Charges. By hand: Returned by the Bank, on the payment. Some reasons also revoke the
  mandate (Configuration > Invoicing > Return Reasons).
- Not proven: no file went to a real bank, and no real file with returns was read.

**Netting** (`pan_accounting_netting`)

- Items of one contact, one company and one currency. For mixed currencies use the reconcile screen.

**Loans** (`pan_accounting_loan`)

- Only for money that is borrowed, in the currency of the company. Equal payments, equal principal,
  or all at the end. The bank payment is matched with the entry. Early repayment is there.
- Interest is booked at each payment. For a year that ends between two payments the interest up
  to that day is an entry by hand.

**Customer statements** (`pan_accounting_partner_statement`)

- Three kinds: open items, transactions between two dates, and detailed. View, PDF, XLSX or Send, in
  the language of the customer. The labels in the XLSX are mostly English.
- For one customer Send opens the email first. For more, a window shows how many get an email and who
  has no address, before anything is sent. Read-only users have no Send.
- Follow-up reminds of what is overdue; a statement only shows where a customer stands.
- The partner ledger is in Reporting > Partner Reports, and on the contact.

**3-way matching** (`pan_accounting_three_way_match`)

- Off after installing. Switch it on per company, with a price tolerance in percent, in amount or
  both. Neither filled in: no price difference passes.
- Should Be Paid on a vendor bill is Yes, No or Exception, with the reason. By hand is possible, on
  the tab Other Info: that answer stays until it is set back to Automatic.
- A payment order with a bill on No or Exception is not confirmed. Pay on the bill only warns.
- Without Inventory, type the received quantity on the purchase order line. A bill without a purchase
  order has no answer and is not stopped.

**Deferrals** (`pan_accounting_deferral`)

- Put a start and an end date on the line. The amount is spread by **months** (the default: the first and
  the last month by their days), by days, or by full months. The choice is in Configuration > Settings.
- An entry per line on posting (the default), or "Manually and grouped": one entry per month with
  Accounting > Closing > Generate Deferral Entries. Generate that month again and it books only what changed.
- When a bill of such a month comes late, the entry gets a to-do.

**Assets that change** (`pan_accounting_asset_change`)

- Modify works from the first day that is not posted. What is posted stays.
- Pause: with a day to resume, or without one until you press Resume. The rest of the schedule moves
  on by the time of the pause, for the same amounts.
- A lower value is one entry, and counts as depreciation. A higher value is an asset of its own, linked,
  that ends with the first one.
- Undo takes back the last change, as long as no depreciation from that date on is posted.

**Analytic budgets** (`pan_accounting_budget_analytic`, `pan_accounting_budget_purchase`)

- Installing it switches analytic accounting on for every user. Its menu takes the place of Budgets.
- Expense and Revenue budgets have positive amounts. In the type Both, costs are negative. Budgets from
  before are Both, so their amounts stay.
- Achieved is what is posted. Committed is that plus confirmed purchase orders that are not billed yet.
- An open budget is locked. Revise makes a new version; the old one stays to look at.
- An order line that goes over its budget is red. It is a warning. Timesheets do not count.

**Financial budgets** (`pan_accounting_budget_financial`)

- Type an amount per account, costs and revenue both positive. It is spread evenly over the months;
  Per Month lets you change each one.
- Copy Actuals takes the same months of an earlier year, with a percentage. Export and Import go by
  Excel: one mistake in the file and nothing is imported.
- The report has Actual, the budget, the difference and its percentage. A month that is cut by the
  period counts by its days.
- For a balance sheet account, type the change in the month, not the balance.

**Automatic transfers** (`pan_accounting_transfer`)

- Use one for each account. Of an account that two of them move, or of a circle, the second one does
  not start.

**Unrealized currency gains and losses** (`pan_accounting_currency_revaluation`)

- Choose a day, check the rates (or type another one), and press Create Entry. The entry is taken back
  on the next day. Again for the same day books only what changed.
- Receivables, payables, bank, and balance sheet accounts with a foreign currency of their own count.
  Fixed assets, prepayments, equity, and VAT or stock bought in another currency do not. Exclude on the
  report leaves out an account, for all its currencies.
- On a bank account in a foreign currency Community books no realized difference when money leaves it.
  The report keeps showing that; a definite correction is an entry by hand.

**Cash flow statement and executive summary** (`pan_accounting_statements`)

- The cash flow goes by account type. A tag Operating, Investing or Financing Activities on an account
  goes before its type. A change in the value of an asset without a payment is not in it.
- Short-Term Cash Forecast: what customers owe less what you owe vendors, overdue or due within 30
  days. The bank balance is not in it.

**Consolidation** (`pan_accounting_consolidation`)

- Choose from every company you have access to, ticked in the company menu or not. Each has a column,
  with one for eliminations and one for the group.
- Results and equity go at the rate of the day of each entry, other balances at that of the last day.
  Enterprise uses an average rate, so figures differ a little from it.
- Eliminate Between Companies takes out receivables, payables, income and expenses with a company of
  the group as contact. For loans between companies, participations and capital: tick Eliminate in
  Consolidation on the account.
- Run the currency revaluation first. A debt in a foreign currency gives an elimination difference
  otherwise.
- Not there: a share below 100%, profit on stock sold within the group, goodwill, posting.

**Closing and year end** (`pan_accounting_year_end`)

- Make a closing for a month, quarter or year, press Start Review, and go down the list. A check that
  finds nothing is Passed. View shows the items of the others; then Reviewed, or Anomaly with a note.
- Close shows what is still open and sets the lock dates. Close and Reopen are for the administrator.
- Add checks of your own in Configuration > Accounting > Closing Checks.
- Tax Returns Due (Reporting > Taxes & Fiscal) has the VAT returns, ICP, listings, OSS and Intrastat, as
  far as installed. A Dutch return counts as filed when it is final, not when it is posted.
- For a Belgian listing press Mark as Filed: nothing else records it. An Intrastat month without a
  declaration is not named, because nothing here knows who must declare.
- Year-End Reports gives a PDF, or one XLSX with a sheet per report. The PDF shows 200 rows of a list at
  most, the XLSX has them all. Turnover against the VAT returns is for Dutch companies only.

**Tax closing** (`pan_accounting_tax_closing`)

- It decides per company. A company with the Dutch or the Belgian return closes with that return: there
  is no Tax Closings for it, and the server refuses one. It does get one for another country where it has
  a foreign VAT number.
- Post brings the VAT accounts to one amount to pay or reclaim, on the accounts of the tax group, and sets
  the tax lock date. Choose the tax office in Configuration > Settings first. A period can be closed from the
  day after it.
- Close in order, without a gap. What is entered late goes in the next closing, or in the same one with
  Post Changes.
- One Stop Shop VAT and VAT that waits for payment stay on their account. So does an entry without a tax
  or a tax grid, such as an opening balance.
- Reset to Draft takes the entry back, but the tax lock date stays: use an exception.

**One Stop Shop** (`pan_accounting_oss`)

- One return per quarter: Update, look at the messages, type it over at your tax office, press Mark as
  Filed. That books the debt. A quarter without sales is filed too. There is no upload file, and nobody
  has typed one over at a tax office yet.
- What is filed does not change. A late invoice or a credit note is a correction of its own quarter on the
  next return, up to three years back. On a credit note without its invoice, fill in OSS Supply Date.
- Rates are those of the European Central Bank on the last day of the quarter: Get Exchange Rates.
- Without OSS it warns when distance sales go over 10,000 euros. Sales in the Point of Sale
  without an invoice are not seen.
- Not in it: the import scheme, the non-Union scheme, a fixed establishment in another member state.

**Intrastat** (`pan_accounting_intrastat`)

- First set the transport mode in Configuration > Settings, and on each product the commodity code (8 digits),
  weight and country of origin.
- One declaration a month for arrivals and one for dispatches: Generate Lines, look at To Check, Confirm,
  Mark as Done.
- Lines come from posted invoices and bills. Goods without an invoice are added by hand, and stay.
- A credit note is goods returned, a lower price, or not delivered (Other Info > Reason for Intrastat).
  The first goes on the other declaration, the others come off the month of the invoice.
- An invoice that changes a month that is done gives a warning. Correct makes the whole month again.
- Thresholds are filled in for Belgium and Germany; add those of another country in Configuration >
  Intrastat > Thresholds. There is a file for the Dutch office only.

**Intrastat for the CBS** (`pan_l10n_nl_intrastat`)

- Confirm makes the Excel file for IDEP+ (button File for CBS). Import it there with the templates "Intra
  Excel ICL" (dispatches) or "Intra Excel ICV" (arrivals), send it, then Mark as Done. An empty month has
  no file.
- The CBS has no threshold: it sends a letter to who has to declare.
- Compare with VAT Return puts 3b or 4b next to Intrastat and names each difference.
- Not proven: the file was compared with the public templates, not imported in the real IDEP+.

## Worked around, to report to the OCA

Bugs in OCA modules that we found and worked around, module by module, are in
[docs/PARITY.md](docs/PARITY.md#worked-around-to-report-to-the-oca). Of use to a developer:
`account.bank.statement.line.pan_book_on_account(account_id, label)` books a line on an account, and a call to
Reconcile with nothing to match is refused.

## Not there yet

- Filing a return from Odoo, and tax return forms for countries other than the Netherlands and Belgium.
  There the VAT report has the amounts and the tax closing the entry.
- A Dutch correction return (suppletie), the scheme for small businesses in other EU countries (EU-KOR),
  and the RGS chart mapping.
- Reading bills with OCR, and cheque printing beyond Community's own.
- A customer who signs a direct debit mandate online, and starting payments at the bank from Odoo.

The full list, with the reasons: [docs/PARITY.md](docs/PARITY.md).

# Dutch Bookkeeping for Odoo Community (`pan_l10n_nl_books`)

Keep the books of a Dutch company in Odoo 19 Community instead of Exact:
the VAT return (btw-aangifte, rubrieken 1a to 5g), the ICP declaration
(opgaaf intracommunautaire prestaties) and the XAF audit file, plus a general
ledger and a trial balance. The returns and the audit file are in Reporting > Taxes & Fiscal, the
ledgers in Reporting > Ledgers, or Reporting > OCA accounting reports without `pan_accounting`.

> **To be checked by an accountant.** Nothing in this repository has been
> reviewed by an accountant yet. Do not file a return with it until one has
> signed off a release (see "Open fiscal questions").

## What it does

- **VAT return.** Pick a period, press Update: every rubriek with its turnover
  and VAT, from the Dutch tax tags Odoo's own `l10n_nl` chart puts on each
  journal item. Next to the exact amounts, the amounts to type into Mijn
  Belastingdienst Zakelijk, in whole euros. Post locks the entries in the
  period; Reset to draft unlocks them. Press Finalize when it is filed.
- **Periods.** New proposes the period after the last return. A period that is not over
  cannot be posted, and no day can be on two posted returns.
- **Corrections.** A posted return: Reset to Draft, Update, Post. After Finalize what changed
  goes on the next return, with Include Undeclared Invoices. A separate correction return
  (suppletie) is not made here: do that in Mijn Belastingdienst Zakelijk.
- **Branches.** A branch without a VAT number, or with that of the company above it, is on the
  return and the ICP of that company. A branch with its own number files itself, so
  fill that number in before the first Update. Whoever makes the return needs access to those
  branches; one that is missing is named.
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
| VAT return screen, rubrieken 1a to 5g, posting and locking | OCA `l10n_nl_tax_statement` 19.0 (AGPL-3) | Dependency, with the fixes below |
| General ledger, trial balance, aged balance | OCA `account_financial_report` 19.0 (AGPL-3) | Dependency, unchanged; needs `date_range` (OCA/server-ux) and `report_xlsx` (OCA/reporting-engine) |
| XAF audit file | OCA `l10n_nl_xaf_auditfile_export` 18.0 (AGPL-3) | **No 19.0 port upstream.** Ported here in `l10n_nl_xaf_auditfile_export/`, OCA licence and authors kept, meant to go back upstream. Fixed: archived accounts, taxes and contacts with entries are on the lists, a branch exports the lists of its parent, and the opening balance has the result of earlier years. The OCA tests pass, one with another expectation: an opening balance has to balance. Version 4.0 is new here, from the [specification](https://odb.belastingdienst.nl/documentatie/xml-auditfile-financieel-xaf-4-0-3/) |
| ICP declaration | OCA `l10n_nl_tax_statement_icp` 18.0 has one, **no 19.0 port** | Built here instead (LGPL-3). OCA's splits goods from services by product type and tax name; Odoo 19's `l10n_nl` already tags rubriek 3b as `3bg` goods, `3bs` services and `3bt` ABC, so this one reads those tags |
| Whole euros, ICP deadline, checks before filing, menu | Not in the OCA | Built here (LGPL-3) |
| Fix: several companies on one return | Bug in OCA `l10n_nl_tax_statement` | It read only the companies that the user had selected, and named nothing |
| Fix: Reset to draft left entries linked | Bug in OCA `l10n_nl_tax_statement` 19.0.1.1.0 | Its `reset()` clears the link on journal items with SQL but not on the entries, so the next Update found nothing. Worked around in `pan_l10n_nl_books`; to report upstream |
| Fix: the sign of turnover | Bug in OCA `l10n_nl_tax_statement` | Turnover got the sign of its VAT, so a correction of the VAT, or credit notes in a rubriek without VAT, could turn it around. Now as in Odoo's own report |

Not here and not in the OCA for 19.0: filing straight to the Belastingdienst
(SBR/Digipoort), the RGS chart mapping, and `l10n_nl_tax_statement_date_range`.

## Dutch modules you install apart

**Closing entry** (`pan_l10n_nl_tax_closing`, by itself where `pan_accounting_tax_closing` is)

- Post moves the VAT of the return to 1590, in whole euros as filed, and the cents to 4950 or 4960 or
  the account in the settings. The tax lock date goes to the end of the period.
- Reset to Draft takes the entry back, unless a payment is matched with it.
- A return from before this module gets nothing by itself. The button Closing Entry makes it: do not press
  it when you booked the VAT to 1590 by hand.
- When the VAT accounts and the return differ, there is no entry and the return says why.

**VAT group** (`pan_l10n_nl_vat_group`, fiscale eenheid)

- An administrator makes it once in Reporting > Taxes & Fiscal > VAT Groups: the main company, the number for
  the return, and the members with the day they joined.
- Invoices between members have no VAT, by the date of the invoice. A fiscal position you chose on the
  contact goes first.
- The ICP is per company, each with its own VAT number.
- Who joins or leaves on the way makes its own return for the days outside the group.
- Whoever makes the return needs access to all members.

**Small businesses scheme** (`pan_l10n_nl_kor`, KOR)

- Fill in the first day in Configuration > Settings, Taxes. From that day sales have 0% KOR with the note for
  article 25, and VAT on bills is cost. Prices do not change, so check a price list with VAT included.
- The day of the invoice decides. An invoice with VAT, or a line without any tax, is stopped at posting:
  press Update KOR Taxes. An exempt sale keeps the tax 0% Exempt; tick Counts for the KOR on that tax when it
  counts for the limit.
- VAT that is reverse-charged to you (2a, 4a, 4b) is still to be paid. The return says when to ask for an
  "incidentele btw-aangifte", and when there is nothing to file.
- From 16,000 euros a year there is a to-do. The invoice that goes over 20,000 is refused: it has VAT itself.
  Then fill in the day before as last day.
- In the Point of Sale choose the fiscal position Small Businesses Scheme (KOR) yourself.
- By hand: signing up and off, the adjustment of VAT on goods in use (herziening), the margin scheme.
- Ask a tax adviser: we keep services to businesses in other EU countries on 3b and the ICP. No page of the
  Belastingdienst says so for the KOR.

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

**Article 23 Permit** is a setting of the company (Configuration > Settings, Taxes), off for a
new company. Customs VAT: enter the amount of the VAT as the price of the line; the whole
line is VAT.

**Goods or service**: across the border, a product of type Service gets the tax for
services (with an S), also when it has the default tax of the company, which is for goods.
This goes for invoices, bills, sales orders and purchase orders. Delivery and discounts on a
sales order follow the goods. At home nothing changes, a tax chosen by hand on the line
stays, and a product of another type keeps what its own tax says. A line without a product
has the tax of its account, or none. So choose the tax for a service there: the return
warns about 0% Import without a product as long as there is no Customs VAT in the period. Point of
Sale and blanket orders do not look at the type.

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

The `pan_` modules are LGPL-3. They depend on AGPL-3 OCA modules, and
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

The tests of `pan_accounting` walk a month as a Bookkeeper: bank files in and matched, reminders,
a SEPA file, an asset, a budget and the lock dates. Those of the reports compare with sums from SQL. The
tests of `pan_l10n_nl_books` book a quarter on Odoo's real Dutch chart and check every rubriek, the
whole-euro amounts, the ICP lines and an XAF export; `tests/test_compare.py` checks that Compare with Odoo
finds every rubriek equal. Each small module has its own. What covers what, and what was only tried by hand:
[docs/SCENARIOS.md](docs/SCENARIOS.md). The OCA commits CI installs are pinned in `tools/oca.txt`.

Written by Rutger's AI agent (Pantalytics), not reviewed by a human.
