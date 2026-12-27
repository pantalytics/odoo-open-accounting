# Scenarios

What people do with these modules, and what has to come out. Covered by:

- `unit`: an Odoo test, named by its class or file. `tools/ci_test.sh` runs them all.
- `browser`: `node tools/e2e/run.cjs http://127.0.0.1:8069 [id]`, that makes its own company.
- `by hand`: somebody ran it on that day; there is no script.
- `✗`: nobody ran it, with the reason.

## Menus

| Id | Who | What | Expected | Covered |
|---|---|---|---|---|
| M1 | bookkeeper | opens every menu and its first record | no error | browser |
| M2 | invoicing only | opens every menu | no error | browser |
| M3 | bookkeeper, phone of 390px | opens every menu | no error, nothing wider than the screen | browser |
| M4 | each role | looks at the menu | only what the role may use | unit TestBookkeeperMonth |
| M5 | each role | looks for the VAT return and the audit file | one menu for each for the bookkeeper and the administrator, who can file; none for the others | unit TestDutchBooks |
| M6 | bookkeeper | looks for the VAT return after ours was deleted | OCA's menu shows | unit TestDutchBooks |
| M7 | administrator | opens every menu | no error | browser |

## Bank files

| Id | Who | What | Expected | Covered |
|---|---|---|---|---|
| F1 | bookkeeper | CAMT.053 that names an invoice | the invoice is paid | browser, unit TestBookkeeperMonth |
| F2 | bookkeeper | the same file again | a message, no second line | browser, unit test_camt |
| F3 | bookkeeper | double click on Import | each line once | browser |
| F4 | bookkeeper | a file of zero bytes | a message | browser, unit TestOddFiles |
| F5 | bookkeeper | half a CAMT file, cut anywhere, with or without balances | refused, nothing booked | browser, unit TestOddFiles |
| F6 | bookkeeper | a picture, a PDF, an HTML page, a payment file | a message | browser, unit TestOddFiles |
| F7 | bookkeeper | CSV without a mapping | asks for the mapping | browser, unit test_bank_files |
| F8 | bookkeeper | a file of another bank account | refused, names the account | browser, unit TestOddFiles |
| F9 | bookkeeper | a file in another currency | refused, names the currency | browser, unit TestOddFiles |
| F10 | bookkeeper | MT940 | says to download CAMT.053 | browser, unit TestOddFiles |
| F11 | bookkeeper | Import without a file, then Esc | the dialog stays, then closes | browser |
| F12 | bookkeeper | 300 transactions in one file | within a minute; matched after that | browser |
| F13 | bookkeeper | several accounts in one file or zip | each to its own journal | unit test_camt |
| F14 | bookkeeper | a statement that does not add up | refused | unit test_camt |
| F15 | bookkeeper | a batch with, without and with some amounts | the amount the bank moved | unit test_camt |
| F16 | bookkeeper | a transaction in another currency | the amount on the account | unit test_camt |
| F17 | bookkeeper | transactions the bank has not booked yet | left out | unit test_camt |
| F18 | bookkeeper | two equal transactions in one file | both booked | unit test_camt |
| F19 | bookkeeper | the same period as CSV and as CAMT | a warning | unit test_camt |
| F20 | bookkeeper, other language | the same file again | ignored | unit test_camt |
| F21 | bookkeeper | an OFX file | booked | unit test_bank_files |
| F22 | bookkeeper | downloads that overlap | each transaction once | unit test_bank_files |
| F23 | bookkeeper | CSV in UTF-8, UTF-16, Windows-1252, every line end | names and amounts right | unit TestOddFiles |
| F24 | bookkeeper | a line end inside a description | one transaction | unit TestOddFiles |
| F25 | bookkeeper | amounts with other separators than the mapping | refused | unit TestOddFiles |
| F26 | bookkeeper | numbers, dates and empty cells in Excel | the amount in the cell | unit TestOddFiles |
| F27 | bookkeeper | a word for debit that the mapping does not know | refused | unit TestOddFiles |
| F28 | bookkeeper | a mapping with a column the file does not have | names the column | unit TestOddFiles |
| F29 | bookkeeper | amounts as (12,00), 12,00- and with a real minus sign | negative | unit TestBankFiles |
| F30 | anybody | XML with entities that unfold, or that read a file | refused or harmless | unit TestOddFiles |
| F31 | bookkeeper | an old .xls file | says to save it as CSV or XLSX | unit TestOddFiles |
| F32 | bookkeeper | an amount that is empty, abc, 1e3, or in a short row | refused, names the line | unit TestOddFiles |
| F33 | bookkeeper | af and AF where the mapping says Af | the same word | unit TestOddFiles |
| F34 | bookkeeper | a whole CAMT file with blanks after it | booked | unit TestOddFiles |
| F35 | bookkeeper | more than 200 transactions, in one file or in a zip | matched by a scheduled action, and the import says so | unit TestBankFiles, TestAutoReconcile |
| F36 | bookkeeper | more transactions than the server has time for | refused, says how many fit | unit TestBankFiles |
| F37 | bookkeeper | 5000 transactions with 46,000 open items | imported in 114 seconds on a busy machine, then a second for each 50 | by hand, 24-12-2026 |
| F38 | bookkeeper | the first big file in new books | as fast as later | unit TestAutoReconcile: it does not end without the fix |
| F39 | Belgian bookkeeper | a CODA file, alone or in a zip, twice, with several accounts | each line once, on its own account | unit TestCoda |
| F40 | Belgian bookkeeper | a CODA file cut short, or with totals that do not add up | refused, nothing booked | unit TestCoda, TestCodaFigures |

## Reconciling

| Id | Who | What | Expected | Covered |
|---|---|---|---|---|
| R1 | bookkeeper | picks an invoice, Reconcile | paid | browser |
| R2 | bookkeeper | double click on Reconcile | paid once | browser |
| R3 | bookkeeper | a part is paid, then Unreconcile | the rest is open, then all of it | browser, unit TestRandomBank |
| R4 | bookkeeper | refresh half way | nothing booked, works again | browser |
| R5 | two people | reconcile one line with two invoices | the bank amount is used once | browser |
| R6 | bookkeeper | offline when pressing Reconcile | nothing booked, works again | browser |
| R7 | two people | reconcile one invoice with two lines | paid once, the second is refused | unit TestAutoReconcile |
| R8 | customer | pays too much | the rest is open on the customer | unit TestBookkeeperMonth |
| R9 | customer | pays twice, in one file | paid once, the second line is left | unit TestAutoReconcile |
| R10 | shops, tax office, employees | 60 bank texts (a date, a postcode, a word and a year), each with no, the right and another contact, and the exact, a lower and a higher amount | only what R11 and R18 allow is booked | unit TestAutoReconcile |
| R11 | customer | names our invoice number | booked for the exact amount; a part of it only when the contact is known | unit TestAutoReconcile |
| R12 | bookkeeper | write-off with VAT | the VAT is on the return | unit TestBookkeeperMonth |
| R13 | bookkeeper | invoice of a locked period | reconciled in the open period | unit TestBookkeeperMonth |
| R14 | bookkeeper | 60 random lines, every mix of currencies, parts, undone | the bank keeps its amount, no false exchange difference | unit TestRandomBank |
| R15 | bookkeeper | a rule for amounts between, a percentage, another currency | the right amount | unit TestAutoReconcile |
| R16 | bookkeeper | Bank Fees | on bank costs | unit TestBookkeeperMonth |
| R17 | bookkeeper, phone | picks an invoice, Reconcile | paid | browser T1 |
| R18 | bookkeeper | the reference of a vendor, as "Contributie 2026" | booked only with the contact known and the exact amount | unit TestAutoReconcile |
| R19 | bookkeeper | 400 bank lines against 3000 open items | the query reads each item once, whatever plan the database picks | unit TestAutoReconcile |
| R20 | customer | a Belgian, RF or Dutch reference with a check number | booked for the exact amount, unless the check fails or two items have it | unit TestAutoReconcile |
| R21 | customer | the last digits of a number, as factuur 00009 | booked with the contact known, else a suggestion | unit TestAutoReconcile |
| R22 | bookkeeper | the contact was found by a name that looks like it | a suggestion | unit TestAutoReconcile |
| R23 | customer | names several invoices that add up to the payment | all booked, with the contact known | unit TestAutoReconcile |
| R24 | bookkeeper | a part payment, and the text has a customer number, postcode, time or IBAN group that is also the number of a bill | a suggestion | unit TestAutoReconcile |
| R25 | bookkeeper | deletes the transactions and the statement of a file, imports it again | each transaction once, the bank account right | by hand, 24-12-2026 |
| R26 | bookkeeper | deletes a reconciled transaction, imports it again | the invoice is open, then paid again | by hand, 24-12-2026 |
| R27 | bookkeeper | imports a later statement first, or misses one | booked; the statement says that one is missing | by hand, 24-12-2026 |
| R28 | customer | takes an early payment discount | invoice paid, the discount on its own account | by hand, 24-12-2026 |
| R29 | bookkeeper | registers a payment, then the bank file comes | paid once, matched with that payment | by hand, 24-12-2026 |
| R30 | bookkeeper of another company | looks for our statements | sees none | by hand, 24-12-2026 |
| R31 | bookkeeper, or an API call | Reconcile on a line with nothing to match, or on one that is done | refused; nothing booked twice | unit TestBookOnAccount |
| R32 | API call | books a bank line on an account | booked, also in another currency; refused when reconciled, or for an account of another company or the suspense account | unit TestBookOnAccount |

## Paying and reminding

| Id | Who | What | Expected | Covered |
|---|---|---|---|---|
| P1 | bookkeeper | a bill without a payment method, to the SEPA file | the file is there, the bill keeps its bank account | browser, unit TestPaymentRun |
| P2 | bookkeeper | double click on Create Payment | one payment | browser |
| P3 | bookkeeper | random runs, vendors with one account each, emoji, Arabic, quotes, 300 characters | each account in the file gets what is owed | unit TestPaymentRun |
| P4 | bookkeeper | a credit note in the run | the vendor gets the rest | unit TestPaymentRun |
| P5 | bookkeeper | only a credit note | refused | unit TestPaymentRun |
| P6 | bookkeeper | a bank account nobody trusts | refused | unit TestPaymentRun |
| P7 | bookkeeper | cancels a run and pays again | paid once | unit TestPaymentRun |
| P8 | bookkeeper | a bill that is paid or on another order | refused | unit TestPaidOnce |
| P9 | bookkeeper | a bill that is paid after the order was confirmed | refused at the file | unit TestPaidOnce |
| P10 | customer | paid, part paid, on its way, with a credit note | reminded of what is due only | unit TestPaidOnce |
| P11 | customer | pays between approving and sending | no reminder | unit TestPaidOnce |
| P12 | customer | with No Follow-Up or manual reminders | no reminder | unit TestPaidOnce |
| P13 | bookkeeper | SEPA direct debit | | ✗ not in this set |
| P14 | bookkeeper | two bills of one vendor on two bank accounts | each to its own account in the file | browser, unit TestPaymentRun |
| P15 | bookkeeper | a bank account archived or not trusted after the order was confirmed | refused at the file, names the vendor | unit TestPaymentRun |
| P16 | vendor | reads the text of the payment | their number, else ours with the date as 2026-12-23 | unit TestPaymentRun |
| P17 | invoicing only | Add to Payment Order | | ✗ the button is for bookkeepers |
| P18 | bookkeeper | a bill on a payment order goes back to draft, or is cancelled | refused at Confirm and at the file, names the bill | browser, unit TestPaidOnce |
| P19 | customer | the invoice goes back to draft between approving and sending | no reminder | unit TestPaidOnce |
| P20 | customer | the email of a reminder failed, or it was never sent | | ✗ it counts as sent, so the next run makes the second reminder: to be decided |
| P21 | bookkeeper | a follow-up run with a date in the next year, by mistake | refused after that until the run is deleted; not possible once its reminders are sent | by hand, 24-12-2026 |
| P22 | bookkeeper | a bill on a payment order gets another vendor, or the bank account another owner | refused at Confirm and at the file, names both; a contact of the vendor is fine | unit TestPaidOnce |
| P23 | bookkeeper | a bill on a payment order goes from 100 to 500 | | ✗ the order pays 100 and says nothing; the rest stays open |

## Reports, assets and budgets

| Id | Who | What | Expected | Covered |
|---|---|---|---|---|
| L1-L6 | bookkeeper | general ledger, trial balance, journal ledger, open items, aged balance, VAT report on the screen and as XLSX | opens with dates filled in | browser |
| L7-L8 | bookkeeper | balance sheet, profit and loss | on the screen | browser |
| L9 | bookkeeper | all of them over three random years | equal to the journal items | unit TestRandomBooks |
| L10 | bookkeeper | fiscal year from July, long and short years | the right columns | unit TestReports, test_fiscal_years |
| L11 | bookkeeper | result of earlier years, allocated or not | the balance sheet balances | unit TestReports |
| L12 | bookkeeper | two companies, two currencies, a branch | added up, or refused | unit TestReports |
| L13 | bookkeeper | aged balance on a day in the past | what was open then | unit TestReports |
| L14 | bookkeeper | PDF of the general ledger, the trial balance and the open items | the columns, and totals that are equal | by hand, 24-12-2026 |
| L15 | who may only read | ledgers, balance sheet, profit and loss as PDF and XLSX | made | by hand, 24-12-2026 |
| A1 | bookkeeper | asset over years, random starts, lives and fiscal years, also one that ends within a month | the same amount every month, the first and last by days, all of the value | unit TestDepreciation |
| A2 | bookkeeper | every method and period, salvage value | adds up to the value | unit TestDepreciation |
| A3 | nightly job | depreciation in a locked period | left alone, one activity | unit TestDepreciation |
| A4 | bookkeeper | bill posted from the list, or on its date, and its credit note | asset made, and taken away | unit TestDepreciation |
| A5 | invoicing, other company | changes an asset | refused | unit TestDepreciation |
| A6 | bookkeeper | asset until an end date, 300 random ones | adds up, no line below zero | unit TestDepreciation |
| A7 | administrator | removes an asset with a salvage value, posts it, takes it back | all of the purchase value leaves the account; after the reversal the asset is in use again | browser, unit TestAssetUndo |
| A8 | administrator, phone | the same | the same | browser |
| A9 | administrator | removes an asset in two tabs | the second is refused | unit TestAssetUndo |
| A10 | administrator | takes back a depreciation or a removal: in draft, posted, with the audit trail, with Allow Reversal | a draft is deleted, the rest deleted or reversed | unit TestAssetUndo |
| B1 | bookkeeper | budget against what is booked | equal | unit test_budget |
| B2 | bookkeeper | a budget of zero, of one day, with its dates turned around, copied, deleted | no error | by hand, 24-12-2026 |
| B3 | bookkeeper of another company, who may only read | looks at our budget | sees none; reads it | by hand, 24-12-2026 |

## Dutch filing

| Id | Who | What | Expected | Covered |
|---|---|---|---|---|
| N1 | bookkeeper | VAT return | 21% of the turnover | browser, unit TestDutchBooks |
| N2 | bookkeeper | audit file | valid, version 4.0 | browser, unit TestXaf40 |
| N3 | bookkeeper | random quarters: 21, 9, 0, reverse charge, EU, export, credit notes | return, ICP, Odoo's report and audit file agree | unit TestRandomReturn |
| N4 | bookkeeper | more credited than invoiced | turnover below zero | unit TestRandomReturn |
| N5 | bookkeeper | an entry of an earlier period, after its return | named before filing | unit TestDutchBooks |
| N6 | bookkeeper | EU customer without VAT number | named before filing | unit TestDutchBooks |
| N7 | bookkeeper | cash basis | on the return when paid | unit TestDutchBooks |
| N8 | accountant | audit file: opening balance, storno, foreign currency, odd texts, year from July, nothing booked | valid to the official schema and its consistency rules | unit TestXaf40 |
| N9 | bookkeeper | audit file of a branch, archived accounts | complete | unit test_l10n_nl_xaf, test_dutch_books |
| N10 | bookkeeper | KOR, OSS | | ✗ not in this set |
| N11 | accountant | reads the audit file into other software | | ✗ needs that software |
| N12 | bookkeeper | a tax grid without a tax by hand, each rubriek | named with the amount to add; with that the return is equal to Odoo's report | unit TestDutchBooks |
| N13 | bookkeeper | New on the VAT return | the last month, quarter or year that is over | unit TestDutchBooks |
| N14 | administrator | upgrade with posted returns and old audit files | a note, nothing changed | unit TestDutchBooks, TestXaf40 |
| N15 | bookkeeper | audit file of a company without a VAT number | a warning on the form | unit TestXaf40 |
| N16 | bookkeeper | Post or Finalize while something is left out | asks first, with the amounts, and does not stop it | browser, unit TestDutchBooks |
| N17 | bookkeeper | a tax grid by hand in a quarter that was filed | named in the next return, once | unit TestDutchBooks |
| N18 | accountant | reads the PDF or the Excel file of a return | what was left out is on it, also after posting | unit TestDutchBooks |
| N19 | bookkeeper of another company | opens the dialog of Post for a return of this one | refused | unit TestDutchBooks |
| N20 | bookkeeper | sells: exempt, a service outside the EU, 9% goods exported, a credit note at another rate | none, none, 3a, 1a; equal to Odoo's report | unit TestTaxRules |
| N21 | bookkeeper | buys with reverse charge at 21% and 9%, and an EU service on Dutch real estate | 2a and 5b | unit TestTaxRules |
| N22 | bookkeeper | imports goods without an article 23 permit, and with it; a service from outside the EU | the customs bill at 5b; 4a and 5b; 4a and 5b | browser, unit TestTaxRules |
| N23 | bookkeeper | invoices with reverse charge, or to the EU at 0% | "Btw verlegd" and the VAT number on it; without the number Confirm asks, a credit note not | browser, unit TestTaxRules, TestVatNumber |
| N24 | bookkeeper | sale with foreign VAT (OSS) | not on the return, no warning | unit TestTaxRules |
| N25 | administrator | audit trail of a new Dutch company | posted entries and their PDF cannot be deleted; an XML file or a photo can | unit TestTaxRules |
| N26 | bookkeeper | a product of type Service, with the default tax, sold to or bought from another country | the rubriek and the text for services, on orders too; at home nothing changes; a tax chosen by hand stays | unit TestServiceOrGoods |
| N27 | webshop | a paid order with reverse charge, the customer has no VAT number | order confirmed, payment posted, invoice in draft with an activity; other orders invoiced | unit TestVatNumber |
| N28 | bookkeeper | confirms 5 invoices together, 1 without the VAT number | 4 posted, asked about 1 | unit TestVatNumber |
| N29 | shop | sells with invoice to a customer without the VAT number that the tax needs | the sale goes on, the invoice waits in draft and is not sent | by hand in the till at 1440, 24-12-2026, unit TestVatNumber |
| N30 | shop | closes the register with such an invoice, paid with cash and card, or refunded; posts it later | closed, the to-do stays; then paid, nothing open. Another invoice in draft still stops it | by hand in the till, 24-12-2026, unit TestPosSession |
| N31 | nightly job, three times | posts an invoice without the VAT number | in draft, one activity; the others are posted | by hand, 24-12-2026, unit TestVatNumber |
| N32 | bookkeeper | an invoice line without a product and without a tax | posted | by hand, 24-12-2026 |
| N33 | bookkeeper | a sale without a tax: on an invoice, from the bank, at the till, by entry | named before filing with the amount, not counted; with a tax or 0% Exempt it is gone | unit TestUntaxed |
| N34 | bookkeeper | a bill without a tax, from abroad or from a vendor who charges VAT on other bills | named before filing | unit TestUntaxed |
| N35 | bookkeeper | wages, bank charges, depreciation, insurance, deferred revenue, opening balance, exchange difference | not named | unit TestUntaxed |
| N36 | bookkeeper | a sale without a tax in a period that was filed | named in the next return, once | unit TestUntaxed |
| N37 | bookkeeper | posts an invoice, or adds an older entry, after Update, then presses Post on the return | told to press Update; nothing is linked without its amounts | unit TestUpToDate |
| N38 | bookkeeper | invoices or bills still in draft in the period | named before filing | unit TestUpToDate |

## Modules installed apart

`browser` here is `node tools/e2e/apart.cjs http://127.0.0.1:8069 [id]`.

| Id | Who | What | Expected | Covered |
|---|---|---|---|---|
| D1 | bookkeeper | a bill of a year with a start and an end date | an entry per month, that adds up to the bill | browser, unit TestDeferral |
| D2 | bookkeeper | the same in a foreign currency, a branch, a locked month, a credit note, back to draft | the balance on each day as calculated apart | unit TestDeferral |
| D3 | bookkeeper | a bill of a closed-off month comes late; the cutoff is posted again | a to-do on the cutoff; generating again books the difference | unit TestDeferral |
| D4 | bookkeeper | a cutoff is reversed with its button, on another day, and the reversal is reversed | as if it was never there; then as it was | unit TestDeferral |
| L1 | bookkeeper | a loan, its schedule and Confirm | the payments of the bank's formula | browser, unit TestLoan |
| L2 | bookkeeper | long and short term on any day; the bank payment, also a part of it | as read from the schedule | unit TestLoan |
| L3 | bookkeeper | repays early, changes the interest, cancels | what is posted stays or is reversed; nothing is owed | browser, unit TestLoan |
| L4 | bookkeeper | an entry of the loan is deleted or set to draft | Make Missing Entries, on the loan | unit TestLoan |
| L5 | bookkeeper | an old entry is made again after the schedule changed; a year is locked; a payment is matched | earlier months stay; no way back to draft | unit TestLoan |
| T1 | bookkeeper | rent to two departments, 60 and 40% | an entry per month that is over | browser, unit TestTransfer |
| T2 | bookkeeper | a bill comes late, an entry is reversed, a month is locked | made up for in its own month, or in the first open one | unit TestTransfer |
| T3 | bookkeeper | filters on partner and analytic account | the first line that fits takes it, a mixed distribution is split, the analytic account goes along | unit TestTransfer |
| T4 | bookkeeper | two transfers from one account, or a circle | the second one does not start | unit TestTransfer |
| T5 | bookkeeper | an entry is reversed for a half, or twice; an earlier transfer is taken back after a lock | nothing is left behind, nothing goes over twice | unit TestTransfer |
| F1 | bookkeeper | meals 20% not deductible | the percentage of the day of the entry | browser, unit TestFiscalCategory |
| R1 | accountant | cash flow statement, 150 random entries | opening plus change is closing, equal to SQL sums | browser, unit TestStatements |
| R2 | accountant | executive summary of an empty company | no errors, no figures | browser, unit TestStatements |
| B1 | administrator | connects a bank, the service cannot be reached | told so, nothing is left behind | browser, unit TestPonto |
| B2 | nightly job | fetches, one bank fails | the others go on; a to-do after a day | unit TestPonto |
| B3 | nightly job | the consent ended, and is renewed | no day lost, nothing twice | unit TestGoCardless |
| B4 | bookkeeper | looks for the secret | not readable | unit TestPonto |
| B5 | administrator | a transaction comes late, a renewal is cancelled, the account is in dollars | it still comes; the old consent goes on; refused | unit TestPonto, TestGoCardless |
| B6 | bookkeeper | renames or deletes a transaction, and the bank gives other ids | it does not come again | unit TestPonto |
| B7 | nightly job | the bank gives one reference every month | each month is booked | unit TestGoCardless |
| B8 | nightly job | a second equal payment on a day; the rate or the day of a payment changes; the bank gives no ids | booked once each | unit TestPonto, TestGoCardless |
| B9 | bookkeeper | the bank gives one contract reference for each payment; other ids and another text; one day is fetched by hand | booked once each; what was deleted on other days stays away | unit TestPonto, TestGoCardless |
| B10 | nightly job | a payment with the day and amount of one that was deleted; a transaction that moved a day gets another id; an id is used again a month later | booked once each | unit TestPonto, TestGoCardless |

## Closing, upgrading

| Id | Who | What | Expected | Covered |
|---|---|---|---|---|
| C1 | bookkeeper | bank lines in a closed month | refused, or on an open day | browser |
| C2 | administrator of accounting | sets lock dates without rights on Settings | set | unit TestBookkeeperMonth |
| U1 | administrator | upgrade after records were changed or deleted | changes stay, no error | unit test_upgrade |
| U2 | administrator | uninstall | the menus are back | unit test_upgrade |
| U3 | administrator | install in old books | nothing is depreciated by itself | unit test_upgrade |
| U4 | administrator | upgrade from the released 19.0.1.3.1 with books, audit files and a sheet mapping | an audit file that was made stays 3.2, a new one is 4.0 | by hand, 23-12-2026 |
| U5 | administrator | uninstall and install again | no error | by hand, 23-12-2026 |
| U6 | administrator | upgrade of a Dutch company with entries, changed taxes, a branch and foreign companies | what somebody changed, entries and returns stay; an activity names what was left | unit TestTaxesOfBefore |
| U7 | administrator | installs or upgrades, looks at the home screen | Accounting has our icon of now, also where an older one of ours was; one they chose or uploaded stays; Odoo's own is back after uninstalling | unit test_menu_icon |
