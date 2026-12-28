# What a move from Odoo Enterprise has to put where

For the person who builds the migration from an Enterprise backup to Odoo Community with these modules. Per
module: which field holds what, and what has to be filled in before the first use.

What is said here about Enterprise comes from its public documentation. Its code was not looked at, so the names of
its tables and columns are not here: read them from the backup itself. **No backup was seen, and none of this was
tried on one.** What was tested, with our own records, is named with its test.

## How to write

- **Posted entries come over as they are.** They are history. Do not let our buttons make them again: Mark as Filed,
  Post on a tax closing and Create Entry of a revaluation all book. So does Confirm on a loan: fill in
  the day its entries start first.
- **Fields that only a button writes** are refused for every user, also for an administrator, over the API, in an
  import and as a default: "This changes with the buttons only." An empty value is allowed on a new record. They are
  the state of a loan, a transfer, a tax closing and an OSS return, and the links in the table below.
- **Only the superuser writes them.** There are two ways:
  1. A script on the server, in `odoo shell` or in a module. `env["account.move"].sudo().create({...})`, or create the
     entry as a user and then `move.sudo().write({"pan_loan_id": loan.id})`. The entry keeps its user.
  2. Over the API only: a user with the group Settings creates a server action (`ir.actions.server`, `state = "code"`)
     and calls `run()` on it. Its code may use `.sudo()`. Somebody who only has rights in Accounting cannot create one.
     Delete the action when the migration is done.
- A link stays within its company, also for the superuser. An entry of a tax closing is of one of the companies of that
  closing.
- Do not put such a link on an invoice or a bill. The buttons only take back journal entries, so it would stay.
- Links that were in the database before an update stay as they are. An update does not check them.
- **Defaults are for a new company.** Give what the old one had, also when it is empty there.
- A module that is not named here needs nothing: `pan_accounting_netting`, `pan_accounting_statements`,
  `pan_accounting_budget_purchase`, `pan_l10n_be_coda` and `pan_l10n_nl_books_pos`.

| Model | Fields | Module |
|---|---|---|
| `account.move.line` | `pan_no_cash` | `pan_accounting` |
| `account.move` | `pan_deferral_origin_id`, `pan_deferral_entry_ids`, `pan_deferral_cutoff` | `pan_accounting_deferral` |
| `account.move` | `pan_loan_id` | `pan_accounting_loan` |
| `account.move` | `pan_transfer_id` | `pan_accounting_transfer` |
| `account.move` | `pan_tax_closing_id` | `pan_accounting_tax_closing` |
| `account.move` | `pan_revaluation` | `pan_accounting_currency_revaluation` |
| `account.move` | `pan_be_vat_return_id` | `pan_l10n_be_books` |
| `account.asset` | `pan_change_ids`, `pan_on_hold`, `pan_increase_of_id`, `pan_increase_ids`, `pan_schedule` | `pan_accounting_asset_change` |
| `account.asset.line` | `pan_change_id` | `pan_accounting_asset_change` |
| `account.payment` | `pan_return_id` | `pan_accounting_direct_debit` |
| `pan.loan`, `pan.loan.line` | `state`, `move_ids`, `plan`; `move_id`, `payment_item_id` | `pan_accounting_loan` |
| `pan.transfer` | `state`, `move_ids` | `pan_accounting_transfer` |
| `pan.tax.closing` | `state`, `line_ids`, `move_ids`, `pan_nl_statement_id` | `pan_accounting_tax_closing`, `pan_l10n_nl_tax_closing` |
| `pan.oss.return` | `state`, `move_id`, `payable_item_id` | `pan_accounting_oss` |

## Order

1. Companies and branches, with their VAT numbers, countries and chart of accounts.
2. The modules, then their settings on the company.
3. Contacts, bank accounts, bank journals, products and taxes.
4. Posted entries, invoices and bills, with what is matched with what.
5. Assets, loans, mandates, budgets, filed returns.
6. Lock dates and their exceptions last, because they stop what is written before them.

## Before the first use

| What | Why | Module |
|---|---|---|
| `vat` on a branch that files its own return | Else it is on the return of the company above it, from the first Update on | `pan_l10n_nl_books`, `pan_l10n_be_books`, `pan_accounting_tax_closing` |
| `tax_lock_date`: the last day of the last period that was filed | Belgium starts to count after it | `pan_l10n_be_books` |
| The first period that is closed or posted here | What is older counts as settled elsewhere, and gives no warning | `pan_l10n_nl_books`, `pan_accounting_tax_closing`, `pan_accounting_oss` |
| Article 23 permit, KOR dates, monthly or quarterly return | They decide the taxes and the periods | `pan_l10n_nl_books`, `pan_l10n_nl_kor`, `pan_l10n_be_books` |
| Creditor identifier, and all of a mandate in one `create()` | The file cannot be made without it; a used mandate cannot be changed | `pan_accounting_direct_debit` |
| The day each member joined a VAT group | Enterprise has no dates for it | `pan_l10n_nl_vat_group` |
| `pan.return.filed` for Belgian listings that were filed | Else they show as late | `pan_accounting_year_end` |
| No start and end date on lines whose deferral entries come along | Posting them spreads the amount again | `pan_accounting_deferral` |
| Depreciation that is due | The nightly action is off after the install when the books have depreciation waiting. Look first, then Post Depreciation | `pan_accounting` |

## Not known

- What an Enterprise backup calls anything, and whether it holds what its documentation shows on the screen.
- The day of the last collection of a mandate: the documentation names no field for it.
- The state of returns, OSS returns and checks that Enterprise kept.
- How an asset on hold, or a deferral that is under way, gets its history here. Nobody has built it.

# Bank and payments

## `pan_accounting`

- `credit.control.line.send_failure`, `send_failure_detail`: why the email was not sent; only with `state = email_error`. Leave empty. A line taken over as `sent` counts as a reminder; `email_error`, `queued` and `to_be_sent` do not, and hold the invoice at its level.
- `account.payment.line.bill_open_amount`, `bill_currency_id`, `bill_bank_id`, `bill_date_due`: what the bill said when the amount was set. They fill themselves at `create()`. Give `amount_currency` for a part payment.
- `account.move.line.pan_no_cash`: set it on the items of entries that only revalue assets (an increase or a decrease
  in value, and their reversals), without a bank or cash account in the entry. Without it they are in the cash flow
  statement (`pan_accounting_statements`) under investing and financing. A changed cash flow statement that is taken
  over needs the condition on `pan_no_cash` in its rows.
- `account.lock_exception` is Community's own table and comes along as it is.

## `pan_accounting_bank_sync`

- Nothing comes along: connect each bank again, in this database, by a person. The consent of the old connection does not count here.
- `online.bank.statement.provider.pan_date_from`: the first day that is fetched. Take the day after the last transaction in the books.
- `pan.bank.transaction` is what the bank sent. Do not fill it.

## `pan_accounting_direct_debit`

Taking over a mandate is tested (`tests/test_mandate.py`, `test_taken_over_as_it_was`): a plain `create()` keeps every value given. It sends no mail, uses no number of the sequence, does not change the customer's payment method, and does not send a first collection.

### Order

1. Install `pan_accounting_direct_debit`.
2. `res.company.sepa_creditor_identifier`: the creditor identifier. Spaces and dashes are taken out, small letters become capitals, the check number (mod 97) must be right or the write is refused. One company, one identifier. A bank with an identifier of its own: `account.payment.method.line.sepa_creditor_identifier` on the direct debit line of that bank journal; empty means that of the company.
3. Customers (`res.partner`), then their IBANs (`res.partner.bank`, `company_id` empty or the company of the mandate).
4. Our bank journals with `bank_account_id` (an IBAN, journal in EUR). The payment method "SEPA Direct Debit" is made on them by itself; do not create it. Find it with `payment_method_id.code = 'sepa_direct_debit'` and the journal.
5. `account.banking.mandate`, one `create()` per mandate with everything in it at once. Do not call `validate()`: that is the button, and it also sets the customer's payment method.
6. `res.partner.property_inbound_payment_method_line_id` (per company: write `with_company(company)`) = the line of step 4, for customers whose invoices are collected.
7. Invoices after that. `account.move.mandate_id` fills itself on invoices with that payment method: the valid mandate of the customer. Give it to keep another one.

### `account.banking.mandate`

| Field | Value |
|---|---|
| `unique_mandate_reference` | the reference as the bank knows it, at most 35 characters (longer is refused, not cut). Unique per company. Always give it: without it a new number is made |
| `partner_id` | the customer, the same contact that owns the IBAN |
| `partner_bank_id` | the IBAN of the customer. Required for valid. Must be of `partner_id` |
| `company_id` | the company that collects. A branch has its own mandates |
| `format` | CORE: `sepa_core`; B2B: `sepa_b2b` |
| `type` | `recurrent`, or `oneoff` for one collection |
| `signature_date` | date signed. Required for valid, not in the future |
| `state` | draft: `draft`; active: `valid`; revoked: `cancel`; closed: `expired` |
| `pan_end_date` | end date, or empty. An active mandate whose end date has passed becomes `expired` the next night |
| `pan_collected` | True when at least one collection was done: the next one goes as RCUR. False: as FRST. When `last_debit_date` is given and this is not, it becomes True |
| `last_debit_date` | date of the last collection. The 36 months count from here. Not before `signature_date`, or it is refused. Unknown while there was a collection: leave it empty and give `pan_collected = True`; then the mandate does not expire by itself. Empty and `pan_collected` False: the 36 months count from `signature_date` |
| `pan_account_changed` | True only when the customer's IBAN changed after the last collection; otherwise leave it out |
| `scan` | the signed form as a binary, optional |

`write()` later is stricter than `create()`: once `pan_collected` or `last_debit_date` is set, reference, scheme, type and customer cannot change, and another `partner_bank_id` sets `pan_account_changed`. So put everything in `create()`.

What an Enterprise company holds, from the public documentation only (SEPA Direct Debit): customer, IBAN, SDD scheme (CORE or B2B), start date, end date, a unique identifier, and the status draft, active, closed or revoked; the creditor identifier is in the settings. The names of the columns must be read from the backup itself. The documentation names no date of the last collection: take the newest payment that was collected with the mandate.

Not taken over by this module: collections that are at the bank on the day of the move. Let them come in first, or register those payments by hand.

A mandate that was taken over with `pan_collected` goes to the bank as RCUR in its first file here (`test_file_in_every_version`).

## `pan_accounting_loan`

- `pan.loan`: `name`, `company_id`, `partner_id` (the lender), `amount`, `date` (start), `long_term_account_id`,
  `short_term_account_id`, `interest_account_id`, `journal_id`. `interest_rate`, `method`, `months` and `end_of_month` say
  how the schedule was calculated. `pan.loan.line`: `date`, `principal`, `interest`; these are what counts.
- A loan that runs already: give all lines, and in `entries_from` the day the books start here. Before that day no entries
  are made, and all that is owed on it stands on the long-term account. Then press Confirm. Tested on a new loan
  (`test_loan_that_runs_already`), not on a backup.
- `state`, `plan`, `move_ids` and `account.move.pan_loan_id` are written by the buttons.
- Loan entries in the backup that are dated on or after that day have to stay behind: Confirm makes them here.

# Customers and vendors

## `pan_accounting_deferral`

- Settings on `res.company`: `pan_deferral_method` (`day`, `month`, `full_month`; `month` when nothing is given),
  `pan_deferral_generate` (`post` or `manual`), `pan_deferral_journal_id`, `pan_deferred_expense_account_id`,
  `pan_deferred_revenue_account_id`.
- `account.move.line.start_date` and `end_date` (OCA). Posting an invoice with both dates makes its deferral entries. So when the
  old deferral entries come along, leave the dates off those lines, or the amount is spread twice.
- `account.move.pan_deferral_origin_id` and `pan_deferral_cutoff`, and `pan.deferral.line`, are written by the module. How to give an
  old entry its link has not been worked out or tried.
- What Enterprise calls the two dates and the link is to be read from the backup.

## `pan_accounting_three_way_match`

- `account.move.pan_should_be_paid`: `yes`, `no`, `exception` or empty; calculated, do not fill it.
- `account.move.pan_should_be_paid_manual`: same values, empty is Automatic. `pan_should_be_paid_user_id`, `pan_should_be_paid_date`: who and when. Written as a normal user these two are filled by the server; as superuser fill them yourself.
- `res.company.pan_three_way_match` (switch), `pan_match_tolerance_percent`, `pan_match_tolerance_amount`.
- An Enterprise backup may hold the setting and Should Be Paid with Yes, No or Exception per bill, by hand or not. They are known from the public documentation only, not by their technical names. Take over the setting; take over an answer only if it is known to be set by hand, on open bills.

## `pan_accounting_partner_statement`

Nothing is stored but the email in the log of the contact. Enterprise computes its statement too. Nothing to take over.

# Assets and budgets

## `pan_accounting_asset_change`

- `account.asset`: `pan_on_hold`, `pan_increase_of_id` (the asset it increases), `pan_schedule` (Json {"rows": [[first day, last day, booking day, amount]]}, all depreciation lines without value decreases; only for modified assets). `account.asset.line`: `pan_date_from`, `pan_date_to` (the days a line is about), `pan_change_id` (a value decrease). `pan.asset.change`: the history.
- Per the public documentation Enterprise has the status On Hold, Value Decrease entries and Gross Increase assets. Take the lines over as they are, an increase as an asset with `pan_increase_of_id`. An asset on hold needs a `pan.asset.change` of type pause with `before` = {"vals", "rows"} (the plan from before the pause), else Resume has nothing to go on. Nobody has tried this.

## `pan_accounting_budget_analytic`

- `crossovered.budget`: `budget_type` (revenue, expense, both), `state` (draft, confirm = Open, revised,
  validate and done of before, cancel), `pan_revised_id` = the version it replaces.
- `crossovered.budget.lines`: one column per plan (`account_id` for the project plan, `x_plan<id>_id` for
  others), `planned_amount`, `date_from`, `date_to`; `analytic_account_id` is the first of them and is
  filled by itself. Amounts achieved and committed are never stored.
- The documentation of Enterprise names the same things: name, period, type, status, lines with an
  account per plan and Budgeted. Its table names are not in the documentation; read them from the backup.

## `pan_accounting_budget_financial`

- `mis.budget.by.account`: name, `date_from`, `date_to`, `state` (draft, confirmed = Open, cancelled),
  `company_id`.
- `mis.budget.by.account.item`: account, first and last day of the month, `balance` as in the ledger
  (revenue negative). Write items; the line per account (`pan.financial.budget.line`) comes by itself.
  Write them while the budget is in draft.
- The documentation of Enterprise names a budget with a name, and an amount per account in a period. Its
  table names are not in the documentation; read them from the backup.

# Period and reports

## `pan_accounting_transfer`

- `pan.transfer`: `name`, `company_id`, `journal_id`, `frequency` (`month`, `quarter`, `year`), `date_start`, `date_stop`, `account_ids`.
  `pan.transfer.line`: `account_id`, `percent`, `partner_ids`, `analytic_account_ids`. Make them in draft and press Start.
- `date_start` is the first day of the first period that is not transferred yet. An earlier day moves the old amounts again.
- `state`, `move_ids` and `account.move.pan_transfer_id` are written by the buttons.

## `pan_accounting_fiscal_category`

- `pan.fiscal.category`: `code`, `name`, `company_id` (the main company), `account_ids`. `pan.fiscal.rate`: `category_id`, `date_from`,
  `rate` (the percentage that is NOT deductible). It is a report, nothing is booked.

## `pan_accounting_currency_revaluation`

- `account.account.pan_revaluation`: empty (automatic), `yes`, `no`. Enterprise's public screen excludes an account per currency; such an exclusion becomes `no` only when it is for all currencies of the account. The field names in an Enterprise backup are not known here.
- `res.company.pan_revaluation_journal_id`, `pan_revaluation_income_account_id`, `pan_revaluation_expense_account_id`: on the root company; empty means the ones of the realized differences.
- `account.move.pan_revaluation`: true on the entry and on its reversal (`reversed_entry_id`). Do not set it on imported entries of Enterprise: those are history. If the last one is not reversed yet, its reversal has to come along.
- `pan.revaluation*` are transient.

## `pan_accounting_consolidation`

- `account.account.pan_eliminate` (boolean). Nothing in an Enterprise backup maps to it for certain: Enterprise consolidates with ledgers and horizontal groups (public documentation).

## `pan_accounting_year_end`

- `pan.closing`: `company_id`, `kind` (`month`, `quarter`, `year`), `day` (any day in it), `date_from`, `date_to` (computed), `state` (`open`, `review`, `closed`). One per company, kind and period.
- `pan.closing.check`: `closing_id`, `template_id`, `code` (empty for an own check), `name`, `decision` (`reviewed`, `anomaly`, or empty), `note`, `decided_by_id`, `decided_on`; `kept_*` is the copy of the day of closing.
- `pan.closing.template`: `name`, `code`, `for_month`, `for_quarter`, `for_year`, `company_id`, `active`, `sequence`.
- `pan.return.filed`: `company_id`, `code` (`be_intra` or `be_clients`), `date_to` (last day of the period). Make one for
  each Belgian listing that was filed already, else Tax Returns Due shows it as late.
- A Dutch return counts as filed when its `state` is `final`. One that is only `posted` stays on the list, unless it was due
  more than a year ago. So a filed return that is made here as a record
  gets `final`.
- Enterprise, from its public documentation: returns with checks that are to review, reviewed, or an anomaly. No backup was seen, so no names of tables here. Advice: do not take the checks over; take the lock dates, and start with the first open period.

# Tax

## `pan_accounting_tax_closing`

- `pan.tax.closing`: `company_id`, `company_ids`, `country_id`, `date_from`, `date_to`, `date_due`, `journal_id`, `partner_id`, `is_rounded`, `amount_filed`, `state` (`draft`, `posted`). Lines `pan.tax.closing.line`: `company_id`, `account_id`, `tax_group_id`, `partner_id`, `kind` (`vat`, `advance`, `rounding`, `member`, `due`), `balance` (for `vat` as it was on the account). `account.move.pan_tax_closing_id`.
- A company that comes from Enterprise with closing entries: make nothing for the past. The first closing here starts after the last closed period, and older items are left out by themselves. Only what was entered late in Enterprise and not closed there has to be looked at.
- Settings on `res.company`: `pan_tax_office_id`, `pan_tax_closing_journal_id`, `pan_tax_rounding_account_id`, `pan_tax_group_account_id`.
- Enterprise, from its public documentation: closing entries, the tax lock date, and the accounts on the tax groups, which are Community fields. Not proven on a backup.
- Do not make a `pan.tax.closing` for the own country of a company with the Dutch or the Belgian return: it is refused.

## `pan_accounting_oss`

- Model `pan.oss.return`: `company_id`, `year`, `quarter` ("1" to "4"), `reference`, `partner_id`, `journal_id`. Lines `pan.oss.return.line`: `part` (`supply` or `correction`), `quarter` (first day), `country_id`, and for a supply `supply` (`goods`, `services`), `dispatch_country_id`, `rate`, `rate_type`, `base`, `vat` (euros). `pan.oss.return.country` and `pan.oss.return.rate` (`currency_id`, `day`, `rate` = units for one euro).
- To take over returns that were filed before: create them as draft with their lines, `move_ids`, the rates and countries, then write `state` = `filed`. Without `source` on a line its euros count. Then late entries and credit notes become corrections by themselves. `move_id` is the old closing entry, if there is one. Do not press Mark as Filed: that books again.
- `account.tax.pan_oss_country_id` fills itself from the fiscal position. For a tax without one, write it. A tax is an OSS tax when its repartition lines have the tag `l10n_eu_oss.tag_oss`.
- Enterprise, from its public documentation: the OSS return is a tax report with closing entries, so a backup holds the entries, and at most the state of the return, not our lines. Not proven on a backup. Without old returns: start with the first quarter that was not filed.

## `pan_accounting_intrastat`

- `product.template.hs_code_id` (`hs.code`, `local_code` = 8 digits, `intrastat_unit_id`), `origin_country_id`, `weight`; `product.category.hs_code_id`.
- `account.move`: `src_dest_country_id`, `intrastat_transaction_id`, `intrastat_transport_id`, `src_dest_region_id`, `pan_intrastat_skip`, `pan_intrastat_refund` (`return`, `price`, `cancel`, empty).
- `res.company`: `intrastat_transport_id`, `intrastat_region_id`, `intrastat_accessory_costs`.
- An Enterprise backup may hold, going by the public documentation only: the commodity code, supplementary units and origin of a product; the Intrastat country, transport mode and transaction code on invoices; default transaction codes and region in the settings. The technical names are not known here. It has a report, not saved declarations as here: earlier months cannot be taken over.
- `pan_l10n_nl_intrastat` saves nothing of its own, apart from the file on the declaration.

# Netherlands

## `pan_l10n_nl_books`

- `l10n.nl.vat.statement` (OCA) is the return: `company_id`, `from_date`, `to_date`, `state` (`draft`, `posted`, `final`). Its entries have
  the link `l10n_nl_vat_statement_id`.
- **Fill in `res.company.vat` on a branch that files its own return BEFORE the first Update.** Without it, or with the number of the
  company above it, the branch is on the return of that company.
- Returns that are posted do not change. A draft gets the branches at the next Update. `pan_branch_ids` is filled by itself: leave it empty.
- Returns that overlap already stay as they are; only posting looks at it.
- The first return that is posted here decides what counts as "from before". Older entries give no warning. So post the first return here
  for the first period that was not filed elsewhere, and take the old returns over as documents, not as records.
- `res.company.pan_article_23`: whether the company has the permit for VAT on import. In a database with entries it is on after the
  install, so that nothing changes: check it.
- Enterprise, from its public documentation: the Dutch return is a tax report with closing entries. There is no record here that they map to.

## `pan_l10n_nl_tax_closing`

- `pan.tax.closing.pan_nl_statement_id`: the return. Do not make closings for returns of before.

## `pan_l10n_nl_vat_group`

- `pan.l10n.nl.vat.group`: `name`, `vat`, `company_id`; members `pan.l10n.nl.vat.group.member`: `company_id`, `date_from`, `date_to`. `l10n.nl.vat.statement.pan_vat_group_id`. `account.fiscal.position.pan_vat_group` marks the position that is made for each company.
- Enterprise, public documentation: a tax unit has name, country, companies, main company and tax ID, no dates. Ask for the day each joined. A 0% fiscal position on the contacts of members, made by hand, goes first; take it off the contact to use ours. Not proven on a backup.

## `pan_l10n_nl_kor`

- `res.company.pan_kor_start`, `pan_kor_end` (dates, on the main company). Write them after the entries are in: nothing posted changes.
- `account.tax.pan_kor_turnover`: counts for the limit. Set by the install for the taxes of the chart. For taxes with other ids in the backup, tick it, and add them to Original Taxes of the KOR taxes.
- External ids: `account.<company>_pan_kor` (fiscal position), `_pan_kor_verkoop`, `_pan_kor_ink_21/9`, `_pan_kor_verlegd_21/9`, `_pan_kor_eu_21/9`, `_pan_kor_buiten_eu_21/9`, `_pan_kor_douane`.
- Enterprise: its public documentation has nothing about the KOR. Expect a fiscal position or a 0% tax that somebody made. Not proven on a backup.

# Belgium

## `pan_l10n_be_books`

- `res.company.pan_be_vat_periodicity`: `month` or `quarter` (quarter when nothing is given). Fill it in before the first return.
- `res.company.tax_lock_date`: the last day of the last period that was filed elsewhere. Only what is after it counts for the first return.
- `res.company.vat` on a branch that files itself; "/" counts as none.
- `pan.l10n.be.vat.return` (`company_id`, `year`, `period`, `state`): make none for the past. An amount that was left below zero in grids 81 to 83 or
  86 to 88 of the last return is not taken over: correct it with an entry on that grid. Nobody has tried this.

Written by Rutger's AI agent (Pantalytics), not reviewed by a human.
