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
| M5 | bookkeeper | looks for the VAT return and the audit file | one menu for each | unit TestDutchBooks |
| M6 | bookkeeper | looks for the VAT return after ours was deleted | OCA's menu shows | unit TestDutchBooks |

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
| F12 | bookkeeper | 300 transactions in one file | within a minute | browser |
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

## Reconciling

| Id | Who | What | Expected | Covered |
|---|---|---|---|---|
| R1 | bookkeeper | picks an invoice, Reconcile | paid | browser |
| R2 | bookkeeper | double click on Reconcile | paid once | browser |
| R3 | bookkeeper | a part is paid, then Unreconcile | the rest is open, then all of it | browser, unit TestRandomBank |
| R4 | bookkeeper | refresh half way | nothing booked, works again | browser |
| R5 | two people | reconcile one line with two invoices | the bank amount is used once | browser |
| R6 | bookkeeper | offline when pressing Reconcile | nothing booked, works again | browser |
| R7 | two people | reconcile one invoice with two lines | paid once | unit TestAutoReconcile |
| R8 | customer | pays too much | the rest is open on the customer | unit TestBookkeeperMonth |
| R9 | customer | pays twice, in one file | paid once, the second line is left | unit TestAutoReconcile |
| R10 | shops, tax office, employees | 50 Dutch bank texts with a date, a postcode or a number that is also a reference | nothing is booked | unit TestAutoReconcile |
| R11 | customer | names the invoice in a sentence, or the end of its number | booked for the exact amount; a part of it only when the line has the customer, else ready to validate | unit TestAutoReconcile |
| R12 | bookkeeper | write-off with VAT | the VAT is on the return | unit TestBookkeeperMonth |
| R13 | bookkeeper | invoice of a locked period | reconciled in the open period | unit TestBookkeeperMonth |
| R14 | bookkeeper | 60 random lines, every mix of currencies, parts, undone | the bank keeps its amount, no false exchange difference | unit TestRandomBank |
| R15 | bookkeeper | a rule for amounts between, a percentage, another currency | the right amount | unit TestAutoReconcile |
| R16 | bookkeeper | Bank Fees | on bank costs | unit TestBookkeeperMonth |
| R17 | bookkeeper, phone | picks an invoice, Reconcile | paid | browser T1 |
| R18 | bookkeeper | a reference of digits or a date | booked only with the contact and the exact amount | unit TestAutoReconcile |
| R19 | bookkeeper | 300 bank lines against 4000 open items | matched within a second | by hand |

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
| P16 | vendor | reads the text of the payment | their number, never that of our entry | unit TestPaymentRun |
| P17 | invoicing only | Add to Payment Order | | ✗ the button is for bookkeepers |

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
| L14 | bookkeeper | PDF of a ledger | | ✗ the sheet and the screen were compared, a PDF was not opened |
| A1 | bookkeeper | asset over years, random starts, lives and fiscal years, also one that ends within a month | the same amount every month, the first and last by days, all of the value | unit TestDepreciation |
| A2 | bookkeeper | every method and period, salvage value | adds up to the value | unit TestDepreciation |
| A3 | nightly job | depreciation in a locked period | left alone, one activity | unit TestDepreciation |
| A4 | bookkeeper | bill posted from the list, or on its date, and its credit note | asset made, and taken away | unit TestDepreciation |
| A5 | invoicing, other company | changes an asset | refused | unit TestDepreciation |
| A6 | bookkeeper | asset until an end date, 300 random ones | adds up, no line below zero | unit TestDepreciation |
| B1 | bookkeeper | budget against what is booked | equal | unit test_budget |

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
| N12 | bookkeeper | private use at 1d by hand, a tax grid without a tax | named before filing, not counted | unit TestDutchBooks |
| N13 | bookkeeper | New on the VAT return | the last month, quarter or year that is over | unit TestDutchBooks |
| N14 | administrator | upgrade with posted returns and old audit files | a note, nothing changed | unit TestDutchBooks, TestXaf40 |
| N15 | bookkeeper | audit file of a company without a VAT number | a warning on the form | unit TestXaf40 |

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
