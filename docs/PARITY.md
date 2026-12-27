# What Odoo Enterprise's accounting does, and what is here

Stock taken on 27 December 2026. The left column comes from Odoo's public documentation
for 19.0 (Finance), not from Enterprise's code. The right columns: Community, the OCA
modules this app installs, and the modules in this repository. "OCA, apart" is a module
that exists for 19.0 and works with this app, but is not installed by it.

**There** means a bookkeeper can do the job, not that the screen is the same.

## Bank

| Enterprise | Here | How, or what is missing |
|---|---|---|
| Bank synchronization | there | `pan_accounting_bank_sync`: Ponto (Isabel Group), or GoCardless for who has an account there. Tested against a fake bank only |
| Import CAMT, OFX, CSV, Excel | there | `pan_accounting` |
| Import CODA (Belgium) | there | `account_statement_import_coda` and `pan_l10n_be_coda` |
| Import QIF | there | `pan_accounting` |
| Import MT940 | not doing | Refused with the advice to take CAMT.053, which the same banks give |
| Reconcile, models, partner mapping, bank fees, write-off | there | `account_reconcile_oca` and `pan_accounting` |
| Matching by itself | there | `pan_accounting`, on numbers and references, no guesses |
| Internal transfers | there | Community and the reconcile screen |
| Loans: schedule, entries, long and short term | there | `pan_accounting_loan`. In the currency of the company, and only money that is borrowed |
| Batch payments, SEPA credit transfer | there | `account_payment_batch_oca`, `account_payment_sepa_credit_transfer` |
| SEPA direct debit and mandates | there | `pan_accounting_direct_debit`, on OCA `account_payment_sepa_direct_debit`. A customer cannot sign a mandate online |
| Payments returned by the bank | there | `pan_accounting_direct_debit`: by hand and from CAMT.053, with the reason |
| Start payments from Odoo at the bank | not doing | Needs a contract with a payment provider. The SEPA file does the job |
| Netting of a customer who is a vendor | there | In the reconcile screen, or with one entry: `pan_accounting_netting`, on OCA `account_netting`, also in a foreign currency |
| Find duplicate bank transactions | there | Bank card > Possible Duplicates |
| Find missing bank transactions | partly | The amount that is missing between two statements. The transactions come with an import, or by fetching the period again |
| Print checks, ISR, Bacs, NACHA | not doing | Hardly used by small companies in the EU. Check layouts: OCA, apart |

## Customers and vendors

| Enterprise | Here | How, or what is missing |
|---|---|---|
| Invoices, credit notes, terms, cash discount, cash rounding, QR code, Peppol | there | Community |
| Follow-up by levels, by mail or letter | there | `account_credit_control` and `pan_accounting`. A failed email does not count, and is sent again with one button. No SMS, no WhatsApp |
| Customer statement | there | `pan_accounting_partner_statement`, on OCA `partner_statement` |
| 3-way matching of vendor bills | there | `pan_accounting_three_way_match`: Yes, No or Exception with the reason. It stops a payment order; Pay on the bill only warns |
| Deferred revenue and expense from the line | there | `pan_accounting_deferral`, from the OCA's start and end date on the line |
| Assets, models, groups, disposal | there | `account_asset_management` and `pan_accounting` |
| Pause an asset, change its value while it runs | there | `pan_accounting_asset_change`. The depreciation accounts are those of the asset profile |
| Reading bills with OCR | not doing | A paid service of Odoo; it is not accounting. Peppol bills come in complete |
| Credit limit | there | Community |
| Expense cards | not doing | Stripe, only for Enterprise |

## Reports

| Enterprise | Here | How, or what is missing |
|---|---|---|
| Balance sheet, profit and loss, with columns to compare | there | `pan_accounting` |
| Cash flow statement | there | `pan_accounting_statements`: the indirect method, by account type or by the tag of the account |
| Executive summary | there | `pan_accounting_statements`. The cash forecast is what is open and due within 30 days. The average days are over the balance at the end |
| General ledger, trial balance, journals, open items, aged balances | there | `account_financial_report` |
| VAT report | there | `account_financial_report`, amounts per tax |
| Tax return with grids, periods | partly | Netherlands: `pan_l10n_nl_books`. Belgium: `pan_l10n_be_books`. Other countries: amounts per tax and a closing entry, no form |
| Return per company in a database with several countries | there | Dutch, Belgian and other companies next to each other, each with its own return, closing entry and lock date |
| Closing entry, tax lock date, debt to the tax office | there | Netherlands: `pan_l10n_nl_tax_closing`. Belgium: with the return. Other countries: `pan_accounting_tax_closing` |
| Filing a return from Odoo | missing | The Dutch return is typed over, the Belgian one is a file for Intervat. Digipoort needs a certificate |
| OSS return: per country, corrections, payment | there | `pan_accounting_oss`. Union scheme only, a list to type over |
| Small businesses scheme (KOR) | there | `pan_l10n_nl_kor`. Not the scheme for other EU countries |
| Tax units, VAT group | there | `pan_l10n_nl_vat_group`, Netherlands only. Other countries: not doing, few small companies have one |
| Carry a tax amount over to the next return | not doing | Belongs to the returns of other countries |
| EC sales list | there | Netherlands: ICP. Belgium: the intra-Community listing, with a file |
| Annual client listing (Belgium) | there | `l10n_be_vat_reports` |
| Intrastat | there | `pan_accounting_intrastat`, on OCA `intrastat_product`. The file of the statistics office for the Netherlands only (`pan_l10n_nl_intrastat`) |
| Audit file (XAF) | there | `pan_l10n_nl_books` |
| Partner ledger | there | `account_financial_report`, opened from the contact |
| Deferred revenue and expense reports | there | Reporting > Management |
| Loan analysis | there | Reporting > Management > Loans |
| Fiscal categories, what is not deductible | there | `pan_accounting_fiscal_category`, with percentages per date. Not per vehicle |
| Audit trail, hashed journals | there | Community |
| Notes on a report, custom reports | partly | MIS Builder: own reports, and notes on a figure. No tax tags as a source |
| PDF and Excel of every report | there | MIS Builder and `account_financial_report` |
| Consolidation | there | With one currency the reports add up. With more: `pan_accounting_consolidation`, with eliminations and the translation difference. No ownership percentage |
| Annual accounts for the chamber of commerce, Silverfin | not doing | Belgium, and a service of another vendor |
| Year-end file for the accountant | there | `pan_accounting_year_end`: PDF and Excel |
| Automatic returns checklist | there | `pan_accounting_year_end`: Tax Returns Due, and a checklist per closing. The Belgian VAT return and listings are on it; a listing is marked as filed by hand |

## Closing and control

| Enterprise | Here | How, or what is missing |
|---|---|---|
| Lock dates, also by journal type | there | `account_lock_date_update`, Community's exceptions stay in force |
| An exception to a lock date, for a person and a time | there | Lock Dates > Add Exception, on Community's own model and log |
| Fiscal years of another length | there | `account_fiscal_year` and `pan_accounting` |
| Result of the year on the balance sheet | there | `pan_accounting`, without a closing entry |
| Automatic transfers between accounts | there | `pan_accounting_transfer` |
| Accrued revenue and expense from orders | there | Community |
| Unrealized currency gains and losses | there | `pan_accounting_currency_revaluation`: a report on a day, and an entry with its reversal the next day |
| Automatic currency rates | there | OCA, apart: `currency_rate_update`. Tried with these apps on made-up rates, up to the revaluation |
| Analytic budgets | there | `account_budget_oca` and `pan_accounting_budget_analytic`: plans, committed amounts, revise, report |
| Financial budgets beside the profit and loss | there | `pan_accounting_budget_financial`, on OCA `mis_builder_budget`. Opened from the budget, not from the profit and loss |
| Analytic accounts, plans, distribution models | there | Community |
| Taxes: cash basis, on margin, retention, fiscal positions, VIES | there | Community |
| AvaTax | not doing | A paid service, for sales tax in the United States |
| Payroll entries | not doing | Another app |

## Decisions

1. **Small modules, and few that come by themselves.** A new install of `pan_accounting` brings Loans, Automatic
   Transfers, Fiscal Categories and the statements along; the others are installed apart. An upgrade of
   `pan_accounting` installs none of them.
2. **OCA where it is good for 19.0.** Used: start and end dates on the line, online bank
   statements with Ponto and GoCardless. There is no loan, spread, cutoff, transfer or fiscal
   category for 19.0.
3. **Ponto first.** GoCardless takes no new customers for its bank data
   (<https://bankaccountdata.gocardless.com/new-signups-disabled>). Who has an account can
   use it.
4. **An entry that somebody can predict.** Deferrals, loans and transfers post on the last
   day of the period, or on the first open day when that is locked. Nothing in a locked period changes.
   Taking back means deleting what may be deleted, and reversing the rest.
5. **Loans: what is due within twelve months is always short term**, by an entry at each
   payment. A schedule that changes today changes the books from today: last year's balance
   sheet did not know it yet. An entry that is made again says what it said before, and one
   that is reversed is reversed on its own day. With
   entries in a locked period, or payments matched with the bank, a loan does not go back to
   draft.
6. **Transfers count what was booked up to the end of a period, less what already went
   over.** A bill that comes late still goes over. Rules are fixed while the transfer runs.
   One account is moved by one transfer at a time, and transfers cannot go round in a circle.
   An amount that is spread over analytic accounts is split over the lines the same way. A
   plan with more than 100%, or less than 0%, cannot be divided: the first line that fits takes all of it.
7. **Fiscal categories are a report.** They book nothing.
8. **The opening balance of a bank account is entered by hand.** A service gives
   transactions, and not always from the first day.
9. **Bank transactions are asked for a week back**, because banks book late. The first day
   that is fetched can have lines from a file already: there the date and the amount decide
   whether a transaction is new, on later days the text and the other account do too. A
   transaction that came from the bank before is known by its id, else by its text, else by
   its date and amount, unless that one was deleted. What
   the bank sent is kept apart from the transaction in the books, so one that somebody
   renamed, or deleted, does not come again. Fetching a period by hand brings back what was
   deleted in it.
   Connecting fetches everything since the chosen day at once: Odoo makes about forty bank
   transactions a second, so above some 4,000 choose a later day and import a file for the
   days before it.
10. **Uninstalling leaves the books as they are.** What is posted stays. Loan entries that
   wait for their day go, the credentials of the bank go, and deferrals know their invoice
   again, and the settings are back, when the module comes back.
11. **A cutoff that is reversed is gone**: the reversal gets the day of the cutoff, and the
   entry of the next day is taken back too. A part of it cannot be reversed.
12. **A payment is stopped before it leaves, not explained afterwards.** A payment order stops when a
   bill changed, or when the 3-way match says No or Exception. Matching is off after installing.
13. **Direct debit: the first collection goes as FRST**, with 14 days' notice and two bank days, per
   bank journal. The fee of a returned collection is never charged to the customer.
14. **A return is corrected in the return.** The entry that closes a VAT return, an OSS return or a
   currency revaluation goes back with its own record, not by itself.
15. **One closing per country.** A company with the Dutch or the Belgian return closes with that
   return. `pan_accounting_tax_closing` is for the other countries, also for a foreign VAT
   number of such a company.
16. **OSS: a correction is the difference** between what the books say now about a quarter and what
   was reported about it. The rates come from the European Commission's database and need a look
   when a country changes its rate.
17. **KOR: an invoice that goes over 20,000 is refused**, because the law puts VAT on that sale.
   Services to EU businesses stay on 3b and the ICP.
18. **Consolidation takes the rate of the day of each entry**, not an average: a year is then the
   sum of its months.
19. **Revaluation is reversed on the next day, always**, and goes to the account itself, as
   Community's own exchange entries do.
20. **Intrastat comes from posted invoices**, not from stock moves. Goods without an invoice are
   added by hand. Thresholds are filled in for Belgium and Germany only, from their own offices.
21. **Closing a period is for the administrator**, reviewing for the bookkeeper. Closing with open
   checks is possible, and named in the log.

## Worked around, to report to the OCA

| Module | What was wrong |
|---|---|
| `mis_builder` | A branch got an empty report. A column over a fiscal year's end left out part of the earlier results. The items behind a figure did not add up to it. "Last fiscal year" stepped by calendar years. A filter also went to budget columns, which do not have the field |
| `account_fiscal_year` | Read-only and invoicing users got an error on the reports, and a branch did not see its parent's fiscal years |
| `account_financial_report` | The trial balance of a branch had no opening balances, and its open items were empty. The VAT report left out taxes without a tag. The ledgers asked for both dates |
| `account_budget_oca` | A budget on an analytic account outside the first plan stayed at zero, and drafts showed in the details |
| `account_statement_import_sheet_file` | Amounts were read wrong by the separators (1234.56 became 123456, "(12,00)" plus 12). The newest transaction first gave the wrong balances. A UTF-8 file with one € in it was read as Windows-1252. The column names were read as a transaction. Debit and Credit had their names the wrong way round |
| `account_statement_import_camt` | With two bank accounts in one file, everything went to the last one. A batch without amounts was booked once per payment, for the whole amount each. Of half a file it booked the half |
| `account_statement_import_file` | Another download or another language booked the same transactions again. A part of an account number was enough to find a journal, and a dash matched the first one, in any company |
| `account_payment_batch_oca` | Add to Payment Order took a bill that was in payment, in draft or cancelled, was not on a bill without a payment method, and put our own bank account on a vendor's credit note. A line kept the amount of the day it was added. A second click on an old screen made the file again |
| `account_credit_control` | It ignored No Follow-Up, customers with manual reminders and payments not matched yet. A reminder asked for the amount of the day it was made, and also went out for an invoice in draft. One whose email failed counted as sent |
| `account_lock_date_update` | Update wrote every lock date, so Community made the exceptions anew |
| `account_asset_management` | Depreciation of a locked period moved to the first open day without a word. A bill posted from the list made no asset, and a credit note left the draft one. With pro rata the first month from the 1st was another amount. Removing an asset left its salvage value on the asset account, and could be done twice. Delete/Reverse Move failed on a draft and with the audit trail. An asset of a branch with the journal of its parent could not post. An early removal counts the days an asset was on hold. The Excel report has the value before a change |
| `account_reconcile_oca` | A customer who pays too much: Reconcile stayed grey. Dropping a foreign invoice left its exchange difference behind. A text like "1" paid the invoice with that digit in its number. An invoice paid twice in one file stopped the import. Rules for amounts between two values, and for a percentage, booked the wrong amount. A call to Reconcile with nothing to match is refused now; `pan_book_on_account(account_id, label)` books a line on an account |
| `account_payment_base_oca` | Not installable once a used payment method had lost its journal |
| `account_payment_sepa_direct_debit` | No first collection (FRST), and no notice to the bank of another IBAN. The day of the last collection was that of the file. Cancelling an uploaded order left the mandate expired or collected |
| `account_payment_mandate` | The first valid mandate was taken, also one that had ended. An invoice could not be saved as long as the customer had not signed |
| `account_payment_return` | The fee was taken off the bank twice. Matching looked in all companies, and booked a line for another amount than the collection |
| `mis_builder_budget` | A month that was cut by the start of a period counted twice in a balance, a balance started at nothing, and every employee could read the budgets |
| `account_statement_import_qif` | 75,46 became 7,546, always the month first, no import on a journal without its own currency. `pan_accounting` reads QIF itself |
| `account_netting` | Foreign invoices were netted at the rates of the invoices, so the wrong amount stayed open |
| `partner_statement` | A contact person gets an empty statement, branches are left out, and the words are in the language of the user instead of the customer |
| `intrastat_product` | Counts every credit note as a new delivery, crashes on an invalid VAT number, a customer in Great Britain or a missing transport mode, and cuts supplementary units to whole numbers |
| `l10n_nl_tax_statement` | A return of several companies depends on the companies that the user has selected |
| `l10n_eu_oss` (Community) | Rates without dates, some of them old |
| `account_statement_import_online` | One bank that fails stopped the others |
| `account_statement_import_online_ponto` | The time was converted twice, so a transaction could land on another day. A transaction that comes late, behind the last one fetched, never came. The currency of the account was not looked at |
| `account_statement_import_online_gocardless` | An expired consent or an error counted as a day without transactions, and that day was never asked for again. The public page without a reference changed other connections. A refused refresh token blocked it for a month, a cancelled renewal ended a consent that worked, one reference on two transactions stopped all of them, or hid the one of the next month, and without a currency on the journal dollars were booked as euros |

## Not proven

- Bank synchronization with a real bank, a real Ponto account or a real GoCardless account.
- Any file at a real office or bank: a SEPA direct debit, a CAMT.053 with returned payments, the Excel
  file in IDEP+, the file for Intervat ([BELGIUM.md](BELGIUM.md)), an OSS return that somebody typed over.
- An accountant or tax adviser who looked at the year-end file, the KOR or the VAT group.
- Large books: Intrastat was measured with 2,000 invoices in a month, the 3-way match with 5,000 bills.
- Moving the data of an Enterprise backup. What goes where: [MIGRATE.md](MIGRATE.md).

Written by Rutger's AI agent (Pantalytics), not reviewed by a human.
