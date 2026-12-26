# What Odoo Enterprise's accounting does, and what is here

Stock taken on 26 December 2026. The left column comes from Odoo's public documentation
for 19.0 (Finance), not from Enterprise's code. The right columns: Community, the OCA
modules this app installs, and the modules in this repository. "OCA, apart" is a module
that exists for 19.0 and works with this app, but is not installed by it.

**There** means a bookkeeper can do the job, not that the screen is the same.

## Bank

| Enterprise | Here | How, or what is missing |
|---|---|---|
| Bank synchronization | there | `pan_accounting_bank_sync`: Ponto (Isabel Group), or GoCardless for who has an account there. Tested against a fake bank only |
| Import CAMT, OFX, CSV, Excel | there | `pan_accounting` |
| Import QIF, MT940, CODA | partly | QIF: OCA, apart. MT940 is refused with the advice to take CAMT.053. No CODA for 19.0 |
| Reconcile, models, partner mapping, bank fees, write-off | there | `account_reconcile_oca` and `pan_accounting` |
| Matching by itself | there | `pan_accounting`, on numbers and references, no guesses |
| Internal transfers | there | Community and the reconcile screen |
| Loans: schedule, entries, long and short term | there | `pan_accounting_loan`. In the currency of the company, and only money that is borrowed |
| Batch payments, SEPA credit transfer | there | `account_payment_batch_oca`, `account_payment_sepa_credit_transfer` |
| SEPA direct debit and mandates | partly | OCA, apart: `account_payment_sepa_direct_debit` |
| Payments returned by the bank | partly | OCA, apart: `account_payment_return` |
| Start payments from Odoo at the bank | missing | Needs a contract with a payment provider. The SEPA file does the job |
| Netting of a customer who is a vendor | partly | In the reconcile screen; apart: OCA `account_netting` |
| Print checks, ISR, Bacs, NACHA | not doing | Hardly used by small companies in the EU. Check layouts: OCA, apart |

## Customers and vendors

| Enterprise | Here | How, or what is missing |
|---|---|---|
| Invoices, credit notes, terms, cash discount, cash rounding, QR code, Peppol | there | Community |
| Follow-up by levels, by mail or letter | there | `account_credit_control` and `pan_accounting`. No SMS |
| Customer statement | partly | OCA, apart: `partner_statement` |
| Deferred revenue and expense from the line | there | `pan_accounting_deferral`, from the OCA's start and end date on the line |
| Assets, models, groups, disposal | there | `account_asset_management` and `pan_accounting` |
| Pause an asset, change its value while it runs | missing | Dispose of it and make a new one, or change the lines that are not posted |
| Reading bills with OCR | not doing | A paid service of Odoo; it is not accounting. Peppol bills come in complete |
| Credit limit | there | Community |
| Expense cards | not doing | Stripe, only for Enterprise |

## Reports

| Enterprise | Here | How, or what is missing |
|---|---|---|
| Balance sheet, profit and loss, with columns to compare | there | `pan_accounting` |
| Cash flow statement | there | `pan_accounting_statements`: the indirect method, by account type or by the tag of the account |
| Executive summary | partly | `pan_accounting_statements`. Without the short-term cash forecast. The average days are over the balance at the end |
| General ledger, trial balance, journals, open items, aged balances | there | `account_financial_report` |
| VAT report | there | `account_financial_report`, amounts per tax |
| Tax return with grids, closing entry, periods | partly | Netherlands: `pan_l10n_nl_books`. Other countries: missing |
| Tax units, VAT group | missing | Few small companies have one |
| Carry a tax amount over to the next return | not doing | Belongs to the returns of other countries |
| Intrastat, EC sales list | partly | The Dutch ICP is there. Intrastat is missing |
| Deferred revenue and expense reports | there | Reporting > Management |
| Loan analysis | there | Reporting > Management > Loans |
| Fiscal categories, what is not deductible | there | `pan_accounting_fiscal_category`, with percentages per date. Not per vehicle |
| Audit trail, hashed journals | there | Community |
| Notes on a report, custom reports | partly | MIS Builder: own reports, and notes on a figure. No tax tags as a source |
| PDF and Excel of every report | there | MIS Builder and `account_financial_report` |
| Consolidation | partly | Companies with one currency add up in the reports. With other currencies: missing |
| Annual accounts for the chamber of commerce, Silverfin | not doing | Belgium, and a service of another vendor |
| Automatic returns checklist | missing | Closing works without it: see Lock Dates |

## Closing and control

| Enterprise | Here | How, or what is missing |
|---|---|---|
| Lock dates, also by journal type | there | `account_lock_date_update`, Community's exceptions stay in force |
| An exception to a lock date, for a person and a time | partly | Community has the model and obeys it. There is no button for it |
| Fiscal years of another length | there | `account_fiscal_year` and `pan_accounting` |
| Result of the year on the balance sheet | there | `pan_accounting`, without a closing entry |
| Automatic transfers between accounts | there | `pan_accounting_transfer` |
| Accrued revenue and expense from orders | there | Community |
| Unrealized currency gains and losses | missing | OCA has it for older versions. By hand, with an entry that is reversed on the first day of the next month |
| Analytic budgets | there | `account_budget_oca` |
| Financial budgets beside the profit and loss | partly | OCA, apart: `mis_builder_budget` |
| Analytic accounts, plans, distribution models | there | Community |
| Taxes: cash basis, on margin, retention, fiscal positions, VIES | there | Community |
| AvaTax | not doing | A paid service, for sales tax in the United States |
| Payroll entries | not doing | Another app |

## Decisions

1. **Six small modules, none of them installed by `pan_accounting`.** A company without a
   loan sees no menu for loans. An upgrade of `pan_accounting` changes nothing for who has it.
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

## Worked around, to report to the OCA

| Module | What was wrong |
|---|---|
| `account_statement_import_online` | One bank that fails stopped the others. Every bookkeeper could read the secrets |
| `account_statement_import_online_ponto` | The time was converted twice, so a transaction could land on another day. A transaction that comes late, behind the last one fetched, never came. The currency of the account was not looked at |
| `account_statement_import_online_gocardless` | An expired consent or an error counted as a day without transactions, and that day was never asked for again. The public page without a reference changed other connections. A refused refresh token blocked it for a month, a cancelled renewal ended a consent that worked, one reference on two transactions stopped all of them, or hid the one of the next month, and without a currency on the journal dollars were booked as euros |

## Not proven

- Bank synchronization with a real bank, a real Ponto account or a real GoCardless account.
- Moving loans, transfers, deferrals and fiscal categories from an Enterprise backup.

Written by Rutger's AI agent (Pantalytics), not reviewed by a human.
