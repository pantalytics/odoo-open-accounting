# What a move from Odoo Enterprise has to put where

Per module: the fields, their meaning and the order. What an Enterprise backup calls them was not
looked up in Enterprise's code: read it from the backup itself. A module that is not named here
needs nothing new.

## `pan_accounting_direct_debit`

The mandate model stands and is tested (`tests/test_mandate.py`, `test_taken_over_as_it_was`): a plain `create()` keeps every value given. It sends no mail, uses no number of the sequence, does not change the customer's payment method, and does not send a first collection.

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

## `pan_accounting`

- `credit.control.line.send_failure`, `send_failure_detail`: why the email was not sent; only with `state = email_error`. Leave empty. A line taken over as `sent` counts, `email_error`, `queued` or `to_be_sent` does not and holds the invoice at its level.
- `account.payment.line.bill_open_amount`, `bill_currency_id`, `bill_bank_id`, `bill_date_due`: what the bill said when the amount was set. They fill themselves at `create()`. Give `amount_currency` for a part payment.
- `account.lock_exception` is Community's own table and comes along as it is.

## `pan_accounting_asset_change`

- `account.asset`: `pan_on_hold`, `pan_increase_of_id` (the asset it increases), `pan_schedule` (Json {"rows": [[first day, last day, booking day, amount]]}, all depreciation lines without value decreases; only for modified assets). `account.asset.line`: `pan_date_from`, `pan_date_to` (the days a line is about), `pan_change_id` (a value decrease). `pan.asset.change`: the history.
- Per the public documentation Enterprise has the status On Hold, Value Decrease entries and Gross Increase assets. Take the lines over as they are, an increase as an asset with `pan_increase_of_id`. An asset on hold needs a `pan.asset.change` of type pause with `before` = {"vals", "rows"} (the plan from before the pause), else Resume has nothing to go on. Not built, not tried.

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

## `pan_accounting_consolidation`

- `account.account.pan_eliminate` (boolean). Nothing in an Enterprise backup maps to it for certain: Enterprise consolidates with ledgers and horizontal groups (public documentation).

## `pan_accounting_currency_revaluation`

- `account.account.pan_revaluation`: empty (automatic), `yes`, `no`. Enterprise's public screen excludes an account per currency; such an exclusion becomes `no` only when it is for all currencies of the account. I do not know the field names in an Enterprise backup.
- `res.company.pan_revaluation_journal_id`, `pan_revaluation_income_account_id`, `pan_revaluation_expense_account_id`: on the root company; empty means the ones of the realized differences.
- `account.move.pan_revaluation`: true on the entry and on its reversal (`reversed_entry_id`). Do not set it on imported entries of Enterprise: those are history. If the last one is not reversed yet, its reversal has to come along.
- `pan.revaluation*` are transient.

## `pan_accounting_oss`

- Model `pan.oss.return`: `company_id`, `year`, `quarter` ("1" to "4"), `reference`, `partner_id`, `journal_id`. Lines `pan.oss.return.line`: `part` (`supply` or `correction`), `quarter` (first day), `country_id`, and for a supply `supply` (`goods`, `services`), `dispatch_country_id`, `rate`, `rate_type`, `base`, `vat` (euros). `pan.oss.return.country` and `pan.oss.return.rate` (`currency_id`, `day`, `rate` = units for one euro).
- To take over returns that were filed before: create them as draft with their lines, `move_ids`, the rates and countries, then write `state` = `filed`. Without `source` on a line its euros count. Then late entries and credit notes become corrections by themselves. `move_id` is the old closing entry, if there is one. Do not press Mark as Filed: that books again.
- `account.tax.pan_oss_country_id` fills itself from the fiscal position. For a tax without one, write it. A tax is an OSS tax when its repartition lines have the tag `l10n_eu_oss.tag_oss`.
- Enterprise, from its public documentation: the OSS return is a tax report with closing entries, so a backup holds the entries, and at most the state of the return, not our lines. Not proven on a backup. Without old returns: start with the first quarter that was not filed.

## `pan_accounting_partner_statement`

Nothing is stored but the email in the log of the contact. Enterprise computes its statement too. Nothing to take over.

## `pan_accounting_tax_closing`

- `pan.tax.closing`: `company_id`, `company_ids`, `country_id`, `date_from`, `date_to`, `date_due`, `journal_id`, `partner_id`, `is_rounded`, `amount_filed`, `state` (`draft`, `posted`). Lines `pan.tax.closing.line`: `company_id`, `account_id`, `tax_group_id`, `partner_id`, `kind` (`vat`, `advance`, `rounding`, `member`, `due`), `balance` (for `vat` as it was on the account). `account.move.pan_tax_closing_id`.
- A company that comes from Enterprise with closing entries: make nothing for the past. The first closing here starts after the last closed period, and older items are left out by themselves. Only what was entered late in Enterprise and not closed there has to be looked at.
- Settings on `res.company`: `pan_tax_office_id`, `pan_tax_closing_journal_id`, `pan_tax_rounding_account_id`, `pan_tax_group_account_id`.
- Enterprise, from its public documentation: closing entries, the tax lock date, and the accounts on the tax groups, which are Community fields. Not proven on a backup.

## `pan_accounting_three_way_match`

- `account.move.pan_should_be_paid`: `yes`, `no`, `exception` or empty; calculated, do not fill it.
- `account.move.pan_should_be_paid_manual`: same values, empty is Automatic. `pan_should_be_paid_user_id`, `pan_should_be_paid_date`: who and when. Written as a normal user these two are filled by the server; as superuser fill them yourself.
- `res.company.pan_three_way_match` (switch), `pan_match_tolerance_percent`, `pan_match_tolerance_amount`.
- An Enterprise backup may hold the setting and Should Be Paid with Yes, No or Exception per bill, by hand or not. I know them from the public documentation only, not their technical names. Take over the setting; take over an answer only if it is known to be set by hand, on open bills.

## `pan_accounting_year_end`

- `pan.closing`: `company_id`, `kind` (`month`, `quarter`, `year`), `day` (any day in it), `date_from`, `date_to` (computed), `state` (`open`, `review`, `closed`). One per company, kind and period.
- `pan.closing.check`: `closing_id`, `template_id`, `code` (empty for an own check), `name`, `decision` (`reviewed`, `anomaly`, or empty), `note`, `decided_by_id`, `decided_on`; `kept_*` is the copy of the day of closing.
- `pan.closing.template`: `name`, `code`, `for_month`, `for_quarter`, `for_year`, `company_id`, `active`, `sequence`.
- `res.company._pan_returns(date_from, date_to)` is where a return app adds its rows. `pan.oss.return` and `pan.tax.closing` are known by name; their fields were compared on 2026-12-27.
- Enterprise, from its public documentation: returns with checks that are to review, reviewed, or an anomaly. No backup was seen, so no names of tables here. Default: do not take the checks over; take the lock dates, and start with the first open period.

## `pan_l10n_nl_kor`

- `res.company.pan_kor_start`, `pan_kor_end` (dates, on the main company). Write them after the entries are in: nothing posted changes.
- `account.tax.pan_kor_turnover`: counts for the limit. Set by the install for the taxes of the chart. For taxes with other ids in the backup, tick it, and add them to Original Taxes of the KOR taxes.
- External ids: `account.<company>_pan_kor` (fiscal position), `_pan_kor_verkoop`, `_pan_kor_ink_21/9`, `_pan_kor_verlegd_21/9`, `_pan_kor_eu_21/9`, `_pan_kor_buiten_eu_21/9`, `_pan_kor_douane`.
- Enterprise: its public documentation has nothing about the KOR. Expect a fiscal position or a 0% tax that somebody made. Not proven on a backup.

## `pan_l10n_nl_tax_closing`

- `pan.tax.closing.pan_nl_statement_id`: the return. Do not make closings for returns of before.

## `pan_l10n_nl_vat_group`

- `pan.l10n.nl.vat.group`: `name`, `vat`, `company_id`; members `pan.l10n.nl.vat.group.member`: `company_id`, `date_from`, `date_to`. `l10n.nl.vat.statement.pan_vat_group_id`. `account.fiscal.position.pan_vat_group` marks the position that is made for each company.
- Enterprise, public documentation: a tax unit has name, country, companies, main company and tax ID, no dates. Ask for the day each joined. A 0% fiscal position on the contacts of members, made by hand, goes first; take it off the contact to use ours. Not proven on a backup.

Written by Rutger's AI agent (Pantalytics), not reviewed by a human.
