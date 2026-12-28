# Scenarios

What people do with these modules, and what has to come out. Covered by:

- `unit`: an Odoo test, named by its class, method or file. `tools/ci_test.sh` runs them all.
- `browser`: `node tools/e2e/run.cjs http://127.0.0.1:8069 [id]`, that makes its own company.
- `by hand`: somebody ran it on that day; there is no script of it here.
- `✗`: nobody ran it, with the reason.

The rows BE1 to BE15, of the Belgian return, are in [BELGIUM.md](BELGIUM.md).

## Menus

| Id | Who | What | Expected | Covered |
|---|---|---|---|---|
| M1 | bookkeeper | opens every menu and its first record | no error | browser |
| M2 | invoicing only | opens every menu | no error | browser |
| M3 | bookkeeper, phone of 390px | opens every menu | no error, nothing wider than the screen | browser |
| M4 | each role | looks at the menu | only what the role may use | unit TestBookkeeperMonth |
| M5 | each role | looks for the VAT return and the audit file | one menu for each for the bookkeeper and the administrator, who can file, and for read-only, who opens and prints them; none for invoicing | unit TestDutchBooks, TestDutchMenus |
| M6 | bookkeeper | looks for the VAT return after ours was deleted | OCA's menu shows | unit TestDutchBooks |
| M7 | administrator | opens every menu | no error | browser |
| M8 | read-only, invoicing, bookkeeper | opens the list and the first record, or a new form, of every accounting menu of the installed modules | no error | unit TestRoleWalk |
| M9 | administrator | updates with the old headings, with a menu that was moved, with a heading that was deleted | the returns are under Taxes & Fiscal; what somebody moved stays | unit TestMenus, test_upgrade_puts_the_returns_together, test_upgrade_leaves_what_was_moved, test_upgrade_after_the_heading_was_moved_or_deleted |
| M10 | each role with a Dutch, a Belgian and a German company | selects one, two or all of them | Dutch and Belgian returns only for a company that files there or still has them, with (NL) and (BE) next to another country | unit TestDutchMenus, TestCompanies, by hand on the screen, 27-12-2026 |
| M11 | administrator | opens Settings | no advert of Enterprise for what is here, no empty heading, no English in Dutch or French | unit TestMenus, by hand on the screen, 27-12-2026 |
| M12 | bookkeeper in French | opens the menus and screens of these modules | French, also where OCA has none | unit TestMenus, by hand on the screen, 27-12-2026; read by nobody who does books in French |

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
| F41 | bookkeeper | imports CAMT, OFX or CODA without an account number, or with a dash, a wildcard or a part of a number | menu: refused, nothing written; card: without a number on that journal, a part is refused | unit TestWhichJournalCamt, TestWhichJournalOfx, by hand on the screen, 27-12-2026 |
| F42 | bookkeeper | the account number is on two journals, in two currencies, or in another ticked company | the chosen journal, the one in the currency of the file, the current company; else refused with the names | unit TestWhichJournalCamt, TestWhichJournalOfx |
| F43 | bookkeeper | CSV or Excel from the menu, with one bank journal | refused: start from the journal | unit TestWhichJournalCsv, TestWhichJournalXlsx, by hand on the screen, 27-12-2026 |
| F44 | bookkeeper | one statement without a number between others | refused, the statement is named | unit TestWhichJournalCamt, TestWhichJournalOfx |
| F45 | bookkeeper of a branch | imports the file of the parent's account | on the parent's journal; not the other way around | unit TestWhichJournalCamt, TestWhichJournalOfx |
| F46 | Belgian bookkeeper | a CODA file with accounts of two companies, both ticked | the accounts of the current company are booked, the others named as skipped | unit TestWhichJournalCoda |
| F47 | Belgian bookkeeper | F41, F42, F44 and F45 with a CODA file | the same | unit TestWhichJournalCoda |
| F48 | bookkeeper | imports a QIF file with several transactions from the card of the second bank account | on that account, days and amounts as in the file | unit TestQif |
| F49 | bookkeeper | imports it again, and one that overlaps | refused; only what is new | unit TestQif |
| F50 | bookkeeper | imports a QIF file without starting from an account, or a broken one | refused with the reason, nothing booked | unit TestQif |
| F51 | bookkeeper | opens Possible Duplicates and deletes one | the pairs only; Odoo's rules hold, a paid invoice is open again | unit TestBankChecks, by hand on the screen, 27-12-2026 |
| F52 | bookkeeper | misses a statement | the next one says how much is missing | unit TestBankChecks, by hand on the screen, 27-12-2026 |
| F53 | bookkeeper | a picture, a PDF or another file that is no statement | refused, with the formats to download | unit TestOddFiles |
| F54 | bookkeeper | a date format as DD-MM-JJJJ or DD-MM-AAAA | read | unit TestOddFiles |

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
| R25 | bookkeeper | deletes the statement and the transactions of a file, imports it again | each transaction once, the bank account right | unit TestBankByHand |
| R26 | bookkeeper | deletes a reconciled transaction, imports it again | the invoice is open, then paid again | unit TestBankByHand |
| R27 | bookkeeper | imports a later statement first, or misses one | booked; the statement says that one is missing | unit TestBankByHand |
| R28 | customer | takes an early payment discount | invoice paid, the discount on its own account | unit TestBankByHand |
| R29 | bookkeeper | registers a payment, then the bank file comes | paid once, matched with that payment | unit TestBankByHand |
| R30 | bookkeeper of another company | looks for our statements | sees none | unit TestBankByHand |
| R31 | bookkeeper, or an API call | Reconcile on a line with nothing to match, or on one that is done | refused; nothing booked twice | unit TestBookOnAccount |
| R32 | API call | books a bank line on an account | booked, also in another currency; refused when reconciled, or for an account of another company or the suspense account | unit TestBookOnAccount |
| R33 | bookkeeper | a payment that names no bill, and one open item of that contact has exactly the amount | proposed on the screen, never booked in the background | unit TestSameAmount |
| R34 | bookkeeper | the same, with two such bills or none | marked On Account; Reconcile asks whose account, and says how many items are open | unit TestSameAmount |
| R35 | hasty bookkeeper | changes the contact of the bank line, and clicks Reconcile | the bill of the old contact is not paid; the question names who is booked | unit TestSameAmount |
| R36 | two people | look at a row, and another payment settles the proposed bill | the proposal goes | unit TestSameAmount |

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
| P13 | bookkeeper | SEPA direct debit | DD1 to DD31 | unit, see there |
| P14 | bookkeeper | two bills of one vendor on two bank accounts | each to its own account in the file | browser, unit TestPaymentRun |
| P15 | bookkeeper | a bank account archived or not trusted after the order was confirmed | refused at the file, names the vendor | unit TestPaymentRun |
| P16 | vendor | reads the text of the payment | their number, else ours with the date as 2026-12-23 | unit TestPaymentRun |
| P17 | invoicing only | Add to Payment Order | the button is not there, and the call is refused | unit TestChangedBill |
| P18 | bookkeeper | a bill on a payment order goes back to draft, or is cancelled | refused at Confirm and at the file, names the bill | browser, unit TestPaidOnce |
| P19 | customer | the invoice goes back to draft between approving and sending | no reminder | unit TestPaidOnce |
| P20 | customer | the email of a reminder failed, was cancelled, deleted or came back, or was never sent | Failed with the reason, same level; the next run passes it over and says so; sent again once | by hand by two people at once, 27-12-2026, unit TestReminderMail |
| P21 | bookkeeper | a follow-up run with a date in the next year, by mistake | refused after that until the run is deleted; not possible once its reminders are sent | unit TestFollowUpNextYear |
| P22 | bookkeeper | a bill on a payment order gets another vendor, or the bank account another owner | refused at Confirm and at the file, names both; a contact of the vendor is fine | unit TestPaidOnce |
| P23 | bookkeeper | a bill on a payment order goes from 100 to 500, or down, gets another bank account or due date | the order names it with both amounts, Confirm and the file are refused; one button takes what is open now | by hand by two people at once, 27-12-2026, unit TestChangedBill |
| P24 | bookkeeper | lowers a line for a part payment, then another bill of the order changes | the part payment stays | unit TestChangedBill |
| P25 | bookkeeper | a credit note on the order changes, or is matched with the bill | taken off once | unit TestChangedBill |
| P26 | bookkeeper | the bill goes from dollars to euros, same number | refused, both amounts with their currency | unit TestChangedBill |
| P27 | bookkeeper | posts a bill again with fewer instalments while it is on an order | refused, names the order | unit TestChangedBill |
| P28 | bookkeeper | with `account_payment_discount`: a bill of 100 with 2% goes to 200 | the line goes from 98 to 196 | by hand, 27-12-2026 |
| P29 | bookkeeper | Send Reminders before anything is approved; Create Payment Lines when nothing is found | told so | unit TestReminderMail, TestPaymentRun |
| P30 | bookkeeper | a button on an old screen of a payment order; cancels one that the bank refused and does it again | refused, the status is named, no second file; possible | unit TestPaymentRun test_old_screens |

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
| L14 | bookkeeper | PDF of the general ledger, the trial balance and the open items | the columns, and totals that are equal | unit TestReportsOnPaper |
| L15 | who may only read | ledgers, balance sheet, profit and loss as PDF and XLSX | made | unit TestReportsOnPaper |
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
| A11 | bookkeeper | asset of a branch with the profile and journal of the parent: depreciate by hand and at night, take back, book again, sell | all entries of the branch, in the journal of the parent; amounts right | unit TestDepreciation test_branch_with_the_profile_of_its_parent |
| A12 | bookkeeper | the same with a company that is no family | refused | unit TestDepreciation test_an_unrelated_company_is_still_refused |
| A13 | two people | Create Move or Post Depreciation on the same line at once, or from an old tab | one entry | unit TestDepreciationOnce |
| B1 | bookkeeper | budget against what is booked | equal | unit test_budget |
| B2 | bookkeeper | a budget of zero, of one day, with its dates turned around, copied, deleted | no error | unit TestBudgetByHand |
| B3 | bookkeeper of another company, who may only read | looks at our budget | sees none; reads it | unit TestBudgetByHand |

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
| N9 | bookkeeper | audit file of a branch, archived accounts | complete | unit test_l10n_nl_xaf_auditfile_export, test_dutch_books |
| N10 | bookkeeper | KOR, OSS | KOR1 to KOR14, OSS1 to OSS14 | unit, see there |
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
| N39 | bookkeeper with one company selected | branch without a number, branch of that branch, branch with its own | the first two on the return and in one ICP line per customer; the last on its own | unit test_one_return, test_who_reports_with_whom |
| N40 | bookkeeper | resets, books something late at the branch, posts again | on the return | unit test_one_return |
| N41 | bookkeeper | branch books late in a locked quarter | named on the next return, added there | unit test_late_in_a_locked_quarter |
| N42 | bookkeeper | archived branch has VAT in the period | named before filing | unit test_an_archived_branch |
| N43 | bookkeeper | the branch gets its own number | off the next update of the draft | unit test_a_branch_gets_a_number |
| N44 | bookkeeper | a posted return from before this version | unchanged; the entries of the branch are named, and named on the next return | unit test_a_posted_one_from_before; by hand on an update |
| N45 | who has no access to the branch | updates | refused, the branch is named | unit test_no_access_to_the_branch |
| N46 | bookkeeper | New after Q3 was posted | Q4, and the title says Q4 | unit test_the_period_of_a_new_return, test_title_with_a_period_given |
| N47 | bookkeeper | posts a second return for Q3 | refused, names the first | unit test_a_period_once, test_a_period_once_in_a_fiscal_unit |

## Modules installed apart

`browser` here is `node tools/e2e/apart.cjs http://127.0.0.1:8069 [id]`, with the id that is named
behind it.

| Id | Who | What | Expected | Covered |
|---|---|---|---|---|
| DEF1 | bookkeeper | a bill of a year with a start and an end date | an entry per month, that adds up to the bill | browser D1, unit TestDeferral |
| DEF2 | bookkeeper | the same in a foreign currency, a branch, a locked month, a credit note, back to draft | the balance on each day as calculated apart | unit TestDeferral |
| DEF3 | bookkeeper | a bill of a closed-off month comes late; the cutoff is posted again | a to-do on the cutoff; generating again books the difference | unit TestDeferral |
| DEF4 | bookkeeper | a cutoff is reversed with its button, on another day, and the reversal is reversed | as if it was never there; then as it was | unit TestDeferral |
| DEF5 | bookkeeper | a year from the 16th by days, months and full months | first month 49.32, 50 and 100 of 1,200 | unit TestDeferral, TestSchedule |
| DEF6 | two people | Generate Deferral Entries for one month at once | booked once, the second is told | unit test_two_cutoffs_at_once |
| LOA1 | bookkeeper | a loan, its schedule and Confirm | the payments of the bank's formula | browser L1, unit TestLoan |
| LOA2 | bookkeeper | long and short term on any day; the bank payment, also a part of it | as read from the schedule | unit TestLoan |
| LOA3 | bookkeeper | repays early, changes the interest, cancels | what is posted stays or is reversed; nothing is owed | browser L3, unit TestLoan |
| LOA4 | bookkeeper | an entry of the loan is deleted or set to draft | Make Missing Entries, on the loan | unit TestLoan |
| LOA5 | bookkeeper | an old entry is made again after the schedule changed; a year is locked; a payment is matched | earlier months stay; no way back to draft | unit TestLoan |
| LOA6 | bookkeeper | looks at the amounts on the form of a loan | with their currency | unit test_amounts_have_their_currency |
| TRF1 | bookkeeper | rent to two departments, 60 and 40% | an entry per month that is over | browser T1, unit TestTransfer |
| TRF2 | bookkeeper | a bill comes late, an entry is reversed, a month is locked | made up for in its own month, or in the first open one | unit TestTransfer |
| TRF3 | bookkeeper | filters on partner and analytic account | the first line that fits takes it, a mixed distribution is split, the analytic account goes along | unit TestTransfer |
| TRF4 | bookkeeper | two transfers from one account, or a circle | the second one does not start | unit TestTransfer |
| TRF5 | bookkeeper | an entry is reversed for a half, or twice; an earlier transfer is taken back after a lock | nothing is left behind, nothing goes over twice | unit TestTransfer |
| FIS1 | bookkeeper | meals 20% not deductible | the percentage of the day of the entry | browser F1, unit TestFiscalCategory |
| STM1 | accountant | cash flow statement, 150 random entries | opening plus change is closing, equal to SQL sums | browser R1, unit TestStatements |
| STM2 | accountant | executive summary of an empty company | no errors, no figures | browser R2, unit TestStatements |
| STM3 | accountant | building worth more over the reserves and over the profit, machine worth less, one bought | only the bought one under investing; adds up to the bank | unit test_a_change_in_value_moves_no_cash, test_random_books |
| STM4 | administrator | updates with the statement as shipped, with a changed amount, with a deleted row | changed; left alone; left alone | unit test_upgrade, test_upgrade_leaves_what_somebody_changed |
| STM5 | accountant | reads the cash forecast with overdue items, other currencies, several companies and a branch | as counted from the entries | unit TestCashForecast, by hand on the screen, 27-12-2026 |
| STM6 | administrator | updates with a changed executive summary, or without it | the forecast is added, own changes stay; a deleted report stays away | unit TestCashForecast, by hand |
| BNK1 | administrator | connects a bank, the service cannot be reached | told so, nothing is left behind | browser B1, unit TestPonto |
| BNK2 | nightly job | fetches, one bank fails | the others go on; a to-do after a day | unit TestPonto |
| BNK3 | nightly job | the consent ended, and is renewed | no day lost, nothing twice | unit TestGoCardless |
| BNK4 | bookkeeper | looks for the secret | not readable | unit TestPonto |
| BNK5 | administrator | a transaction comes late, a renewal is cancelled, the account is in dollars | it still comes; the old consent goes on; refused | unit TestPonto, TestGoCardless |
| BNK6 | bookkeeper | renames or deletes a transaction, and the bank gives other ids | it does not come again | unit TestPonto |
| BNK7 | nightly job | the bank gives one reference every month | each month is booked | unit TestGoCardless |
| BNK8 | nightly job | a second equal payment on a day; the rate or the day of a payment changes; the bank gives no ids | booked once each | unit TestPonto, TestGoCardless |
| BNK9 | bookkeeper | the bank gives one contract reference for each payment; other ids and another text; one day is fetched by hand | booked once each; what was deleted on other days stays away | unit TestPonto, TestGoCardless |
| BNK10 | nightly job | a payment with the day and amount of one that was deleted; a transaction that moved a day gets another id; an id is used again a month later | booked once each | unit TestPonto, TestGoCardless |

## Collecting with direct debit

`pan_accounting_direct_debit`.

| Id | Who | What | Expected | Covered |
|---|---|---|---|---|
| DD1 | bookkeeper | a bank journal with an IBAN in euros | direct debit is on it | unit TestMandate |
| DD2 | administrator | a creditor identifier with a wrong check number | refused | unit TestMandate |
| DD3 | bookkeeper | confirms without a creditor identifier | told what is missing, with a button to Settings | unit TestCollection |
| DD4 | who moves the data | makes a mandate in each status | every value kept, no mail, no new number | unit TestMandate |
| DD5 | bookkeeper | changes reference, scheme or customer after a collection | refused | unit TestMandate |
| DD6 | nightly job | 36 months without a collection, or past the end date | expired | unit TestMandate |
| DD7 | bookkeeper | the file in pain.008.001.08, .001.02 and .003.02 | valid against the XSD, sums equal to Decimal sums | unit TestCollection |
| DD8 | bank | first, recurring, final and one-off, Core and B2B | FRST, RCUR, FNAL, OOFF, each in its own block; one FRST for a mandate | unit TestCollection |
| DD9 | customer | moves to another bank | the next file says so, once | unit TestCollection |
| DD10 | bookkeeper | credit notes and a part that was paid | taken off, invoices closed | unit TestCollection |
| DD11 | bookkeeper | a batch by due date | what is due, with the credit notes; nobody who gets money from us | unit TestCollection |
| DD12 | bookkeeper | collects a part of an invoice, then the rest | both right | unit TestCollection |
| DD13 | bookkeeper | mandate revoked, expired or past its end, before confirming or before the file | refused by mandate and customer | unit TestCollection |
| DD14 | bookkeeper | the same invoice in two orders, a paid one, a click on an old screen | refused | unit TestCollection |
| DD15 | two bookkeepers | confirm, make the file, upload or return at the same time | done once, the other is told | by hand with a script, 27-12-2026 |
| DD16 | bookkeeper | invoice changed or back in draft after it was added | refused with both amounts | unit TestCollection |
| DD17 | bookkeeper | an invoice in dollars; a company that keeps its books in pounds | refused; collected in euros and booked in pounds | unit TestCollection |
| DD18 | bookkeeper | cancels an uploaded order and does it again | invoice open, mandate as it was | unit TestCollection |
| DD19 | customer | reads the invoice, in Dutch, with a payment term in two parts | amount, day, account, mandate and identifier per part | unit TestCollection |
| DD20 | who sends invoices | prints the invoice, tries to collect | the notice is there; no access to orders | unit TestCollection |
| DD21 | bank | one amount for a lot, for a day, for an order, per payment | reconciled | unit TestStatement |
| DD22 | bank | the same amount without a name | proposed, not booked | unit TestStatement |
| DD23 | bookkeeper | cancels an order that is matched with the bank | refused | unit TestStatement |
| DD24 | customer | overdue, collected, cancelled or returned | reminder, none, reminder | unit TestStatement, TestReturns |
| DD25 | bookkeeper | a return by hand with a fee | invoice open, fee on bank charges, nothing left on the way | unit TestReturns, by hand on the screen, 27-12-2026 |
| DD26 | bank | returns in a CAMT.053, apart or in a batch, with or without a fee | the same, by itself | unit TestReturns |
| DD27 | bank | a fee that it does not explain, another reference | not booked | unit TestReturns |
| DD28 | bookkeeper | collects again after a return, also with a one-off mandate | possible; the first return cannot be cancelled then | unit TestReturns |
| DD29 | bookkeeper | a return twice, in the future, or in a locked period | refused, refused, booked in the open period | unit TestReturns |
| DD30 | administrator | uninstalls with an open order | same entries and balances, OCA menus back, the order goes on in OCA | by hand with a script, 27-12-2026; menus unit TestCollection |
| DD31 | bookkeeper | confirms a returned collection without lines, or with a line of 0.00 | refused | unit test_empty_return_is_refused |

## Netting

`pan_accounting_netting`.

| Id | Who | What | Expected | Covered |
|---|---|---|---|---|
| NET1 | bookkeeper | nets an invoice of 1,000 with bills of 250 and 150 | one entry of 400, 600 left to receive | unit TestNetting, by hand on the screen, 27-12-2026 |
| NET2 | bookkeeper | nets 1,000 and 400 in a foreign currency, booked at other rates | 400 on both sides, 600 left at the rate of the invoice, the rest is exchange result | unit TestNetting |
| NET3 | invoicing, read-only | looks for netting | not in Actions, and refused | unit TestNetting |

## Statements for customers

`pan_accounting_partner_statement`.

| Id | Who | What | Expected | Covered |
|---|---|---|---|---|
| PST1 | bookkeeper | open items after a partial payment | equal to the books on that day | unit test_open_items |
| PST2 | bookkeeper | transactions between two dates | ends at the same balance | unit test_activity |
| PST3 | bookkeeper | from a contact person; another currency; a branch | the company's; per currency; together | unit test_contact_person, test_other_currency, test_branch |
| PST4 | bookkeeper | sends to one | the email opens with the PDF | unit test_send_one, by hand, 27-12-2026 (not sent) |
| PST5 | bookkeeper | sends to several, one without address, and again | one email each; the missing one named; not twice | unit test_send_many |
| PST6 | English user, Dutch customer | prints | all Dutch, Dutch dates | unit test_language_of_the_contact |
| PST7 | no accounting rights, other company | opens the report by its address | refused | unit test_rights |
| PST8 | bookkeeper | Partner Ledger on a contact | the items of that contact | unit test_partner_ledger |
| PST9 | administrator | uninstalls | OCA's own actions are back on the contact | by hand, 27-12-2026 |
| PST10 | bookkeeper | customer in a foreign currency, paid at other rates, with unrealized results per month; periods that start and end between them | balance is what is open in the currency, on all three statements | unit test_exchange_differences; books of a whole year by hand |
| PST11 | bookkeeper | invoice in pounds, partly paid in the company's currency, twice | open pounds right on all three; the payment is on it in pounds | unit test_paid_in_another_currency |
| PST12 | invoicing, bookkeeper | sends a statement to one and to many customers | an email each, the PDF on the contact | unit test_who_may_send |
| PST13 | read-only | opens a statement | no Send, View is the first button | unit test_the_buttons_of_each_role |

## 3-way matching

`pan_accounting_three_way_match`.

| Id | Who | What | Expected | Covered |
|---|---|---|---|---|
| TWM1 | bookkeeper | billed before receipt, received in part, received in full | No, Exception, Yes | unit TestShouldBePaid, TestShouldBePaidStock |
| TWM2 | bookkeeper | several bills of one order, a bill twice, a bill of two orders | what came in is given out once, first to the bills that are paid, then by date | unit TestShouldBePaid |
| TWM3 | bookkeeper | 40 random series of orders, receipts, returns, bills, credit notes, payments and answers by hand | as a separate plain Python model says after each step | unit TestRandomMatch |
| TWM4 | bookkeeper | order in dollars, billed in euro or the other way round, rate changes or another rate on the bill | compared in the currency of the order; rounding is no difference | unit TestShouldBePaid |
| TWM5 | bookkeeper | other unit of measure; twelve pieces of a dozen received one by one | same quantity, Yes | unit TestShouldBePaid, TestShouldBePaidStock |
| TWM6 | bookkeeper | other price, discount, tax in the price, tolerance in percent and amount | Exception outside the tolerance | unit TestShouldBePaid |
| TWM7 | bookkeeper | freight on the order, freight that is not, service, free sample, other product | Yes; Exception; by control policy; not looked at; Exception | unit TestShouldBePaid |
| TWM8 | bookkeeper | down payment, too much, twice, not taken off the last bill | Yes; Exception for the others | unit TestShouldBePaid |
| TWM9 | bookkeeper | goods returned, credit note for what did not come, for the price, for all with a new bill | follows | unit TestShouldBePaid, TestShouldBePaidStock |
| TWM10 | invoicing, bookkeeper | set by hand, back to Automatic, in a locked period | stays, says who and when; follows again | unit TestShouldBePaid |
| TWM11 | purchase user, read-only | set by hand | refused; sees answer and reason | unit TestShouldBePaid |
| TWM12 | bookkeeper | payment order with No, with Exception; goods returned between Confirm and the file | stopped with the bill named; also at the file | unit TestShouldBePaidPayment, by hand on the screen, 27-12-2026 |
| TWM13 | invoicing | Pay on a bill with No | warning with the bill, can go on | unit TestShouldBePaidPayment, by hand on the screen, 27-12-2026 |
| TWM14 | administrator | setting for one company or one branch | only the bills of that company | unit TestShouldBePaid |
| TWM15 | two people | receipt lowered while another sets a bill of the same order by hand; an answer that is out of date | both kept; the payment order calculates again and stops | by hand, 27-12-2026 |
| TWM16 | administrator | uninstall with answers, install again | bills stay, the answers and the setting are gone | by hand, 27-12-2026 |

## Assets that change

`pan_accounting_asset_change`.

| Id | Who | What | Expected | Covered |
|---|---|---|---|---|
| ACH1 | bookkeeper | pauses an asset for three months, or until further notice, and resumes; from the 1st or halfway a month | nothing in between, the same amounts after it, the end as much later | unit TestAssetChange, TestPlan, by hand on the screen, 27-12-2026 |
| ACH2 | bookkeeper | pause with days, quarters, years, a fiscal year from July, degressive, a number of depreciations, no pro rata | cost = depreciated + left, to the cent; per day and per month as calculated apart | unit TestAssetChange, TestPlan |
| ACH3 | bookkeeper | longer or shorter life, other salvage value | what is left is spread over the new life | unit TestAssetChange, TestPlan |
| ACH4 | bookkeeper | value decrease, also to nothing | entry, less per month after it; asset reports equal to the accounts | unit TestAssetChange |
| ACH5 | bookkeeper | value increase, then a pause and a new end | linked asset with its entry; both follow | unit TestAssetChange |
| ACH6 | bookkeeper | 60 random assets, any method, one to four changes each | nothing posted changes; the reports equal SQL sums on the accounts | unit TestAssetChange |
| ACH7 | bookkeeper | undo, also with the audit trail, after a part was posted, out of order | as it was; refused when depreciation from that date is posted or a later change is there | unit TestAssetChange, by hand on the screen, 27-12-2026 |
| ACH8 | bookkeeper | a date in a locked period, a posted period, before the last change | refused, with the date | unit TestAssetChange |
| ACH9 | bookkeeper | sells or scraps after a pause, on hold, after a decrease, after an increase; takes it back | depreciation until the day before, not over the pause; nothing left on the accounts | unit TestAssetChange |
| ACH10 | bookkeeper | bill of a modified asset to draft; credit note on it | refused; an asset below zero, that can be modified too | unit TestAssetChange |
| ACH11 | invoicing, read-only, another company | Modify, Undo | refused; invoicing and read-only see the history | unit TestAssetChange |
| ACH12 | two people | modify one asset at once, or in a window opened before | one goes through, the other is told | unit TestAssetChange, by hand, 27-12-2026 |
| ACH13 | administrator | uninstalls with modified assets | entries and lines stay, posting goes on | by hand, 27-12-2026 |
| ACH14 | bookkeeper | increase over the reserve, decrease over the costs, increase paid from the bank; cash flow of the year | only the last is in it, under investing; net equals the change in the bank | unit test_no_cash_in_a_change |
| ACH15 | administrator | updates with changes from before | they are marked, nothing else | unit test_upgrade_marks_older_changes |

## Unrealized currency gains and losses

`pan_accounting_currency_revaluation`.

| Id | Who | What | Expected | Covered |
|---|---|---|---|---|
| REV1 | bookkeeper | invoice of June, revalued in June, July and August, paid for a part in July and the rest in September, year from July | after all reversals the result is the realized difference; each fiscal year has its own part | unit TestRevaluation |
| REV2 | bookkeeper | 24 random invoices, bills and credit notes in euro and pounds, paid in parts by banks in euro and dollars | every month end as calculated apart | unit TestRevaluation |
| REV3 | bookkeeper | bank and loan in euro, stock bought in euro; Exclude, Include | bank and loan at the closing rate, stock not; what was booked for an excluded account goes back | unit TestRevaluation, by hand on the screen, 27-12-2026 |
| REV4 | bookkeeper | the same day again, an invoice that comes late, another rate, from loss to gain | only what changed, each on its account | unit TestRevaluation |
| REV5 | bookkeeper | entry or its reversal to draft, reversed by hand, cancelled, copied, audit trail on | never one without the other | unit TestRevaluation |
| REV6 | bookkeeper | fiscal, hard, tax, sale and purchase lock | refused for the first two; the report still shows | unit TestRevaluation |
| REV7 | bookkeeper | branch, second company, books in dollars and in euro | an entry each; a branch that is not selected is named | unit TestRevaluation |
| REV8 | bookkeeper | no rate | asks for it | unit TestRevaluation |
| REV9 | two bookkeepers | Create Entry at the same moment | one entry | by hand, 27-12-2026 |
| REV10 | invoicing, read-only, bookkeeper, administrator | open, book, exclude | no access; only look; all; all | unit TestRevaluation |
| REV11 | administrator | uninstall and install again with entries posted | entries stay with their reversal, nothing is booked twice | by hand, 27-12-2026 |
| REV12 | scheduled action | rates of the ECB are fetched at night | each day once; without an answer the old rates stay | unit TestRateUpdate |
| REV13 | bookkeeper | revalues May with those rates | 170 gain, as counted by hand | unit TestRateUpdate |

## Consolidation

`pan_accounting_consolidation`.

| Id | Who | What | Expected | Covered |
|---|---|---|---|---|
| CON1 | accountant | euro company in dollars, by hand | as calculated, the difference on its own line | unit TestConsolidation |
| CON2 | accountant | 90 random entries of a company with a year from July, its branch and a euro company; in dollars and in euro; two periods | every row as calculated apart, every column balances | unit TestConsolidation |
| CON3 | accountant | half a year and the other half | together the year; the first half is in the equity of the second | unit TestConsolidation |
| CON4 | accountant | invoice with VAT between two companies, a customer outside | the invoice is out on both sides, VAT and the customer stay | unit TestConsolidation |
| CON5 | accountant | paid between companies at another rate | the realized difference stays a result of the group | unit TestConsolidation |
| CON6 | accountant | participation and capital | out, only the translation difference is left | unit TestConsolidation |
| CON7 | accountant | debt between companies after the currency revaluation | no elimination difference | unit TestConsolidation |
| CON8 | accountant | a branch or company that is not selected, no rate | told so on the screen | unit TestConsolidation |
| CON9 | invoicing, read-only, bookkeeper; a company of somebody else | open | no access; reads; reads; refused | unit TestConsolidation |
| CON10 | accountant with access to more companies than are ticked | opens the report, chooses companies, looks at the accounts and at the items of one that is not ticked | every company to choose from, the same totals as with all ticked; for the items: asked to select the company | unit test_companies_that_are_not_ticked, by hand on the screen, 27-12-2026 |

## Budgets

BA: `pan_accounting_budget_analytic` and `pan_accounting_budget_purchase`. BF: `pan_accounting_budget_financial`.

| Id | Who | What | Expected | Covered |
|---|---|---|---|---|
| BA1 | bookkeeper | random entries on parts of accounts of two plans, credit notes, another currency, in and out of the period | achieved equal to our own sum | unit TestBudgetAnalytic |
| BA2 | bookkeeper | 40 random orders, in units and dozens, two currencies, tax recovered for half, billed in parts, credited, cancelled | committed equal to our own sum | unit TestBudgetPurchase |
| BA3 | bookkeeper | a down payment and the last bill | counted once | unit TestBudgetPurchase |
| BA4 | bookkeeper | six at once click Revise | one new version | by hand, 27-12-2026 |
| BA5 | buyer without accounting | an order over the budget | red line, no error | unit TestBudgetPurchase |
| BA6 | administrator | installs over an approved budget, uninstalls with open and revised budgets, installs again | the old amounts are the same, nothing is lost | by hand, 27-12-2026; unit test_install_over_open_budgets |
| BA7 | bookkeeper | an order confirmed on 31 December, 23:30 UTC, in Amsterdam | counts in January | unit TestBudgetPurchase |
| BA8 | bookkeeper | a credit note that only lowers the price of a bill, or that takes goods back | the first gives nothing back to the order, the second does | unit TestBudgetPurchase |
| BF1 | bookkeeper | 60 random amounts over random periods, up to 20 months, with parts of months | the months add up to the cent, none is more than a cent off | unit TestBudgetFinancial |
| BF2 | bookkeeper | two budgets of April to March, 40 entries, 13 periods that start and end in a month | actual, budget, difference and % equal to our own sum per day | unit TestBudgetFinancial |
| BF3 | bookkeeper | a budget on the bank and revenue in the balance sheet, also in the next year | opening balance plus budget; both sides equal | unit TestBudgetFinancial |
| BF4 | bookkeeper | copies actuals with 5%, twice; February of a leap year | the total right to the cent, once | unit TestBudgetFinancial |
| BF5 | bookkeeper | imports a file with an unknown account, text for a number, a formula, a month twice | refused with the cell, nothing changed | unit TestBudgetFinancial |
| BF6 | bookkeeper | exports and imports in another budget | the same amounts | unit TestBudgetFinancial |
| BF7 | invoicing, employee, who may only read, another company | look at a budget | refused, refused, reads it and its report, refused | unit TestBudgetFinancial |
| BF8 | six bookkeepers | change months of one account at once | every change is there, no month twice | by hand, 27-12-2026 |
| BF9 | administrator | uninstalls with budgets, installs again | OCA's menus back, the amounts the same | by hand, 27-12-2026 |
| BF10 | bookkeeper | the cash flow statement next to a budget | the budget counts whole | unit TestBudgetFinancial test_cash_flow_statement |

## Tax closing

TC: `pan_accounting_tax_closing`. NTC: the Dutch return, `pan_l10n_nl_tax_closing`.

| Id | Who | What | Expected | Covered |
|---|---|---|---|---|
| TC1 | bookkeeper | closes four quarters of a fiscal year from July, two currencies, credit notes | VAT accounts zero after each, debt equals the tax items by SQL | unit test_a_year_from_july |
| TC2 | bookkeeper | presses Post again, also after an exception on the lock | only the difference is booked | unit test_twice_books_what_changed |
| TC3 | bookkeeper | a bill comes late | in the next closing | unit test_late_entry_goes_in_the_next_period |
| TC4 | bookkeeper | filed in whole units | difference on the rounding account; more than 10 is refused | unit test_rounded |
| TC5 | bookkeeper | the bank pays a part | amount due goes down; reset refused until unmatched | unit test_paid |
| TC6 | bookkeeper | resets, also in a locked year | entry taken back, or reversed on the first open day | unit test_back_to_draft, test_back_to_draft_in_a_locked_year |
| TC7 | bookkeeper | VAT on payment | unpaid VAT waits | unit test_cash_basis_waits_for_the_payment |
| TC8 | bookkeeper | branch, member of a VAT group | one entry with the branch; one per member and a debt between them | unit test_branches, test_members_of_a_group |
| TC9 | who has one of the companies | posts for all | refused, the missing company is named | unit test_member_that_is_not_selected |
| TC10 | invoicing, read-only, bookkeeper, administrator | opens, posts | nothing; reads; both others post | unit test_roles |
| TC11 | bookkeeper in Belgium | one quarter to pay, one to reclaim | 4512, 4112 | unit TestBelgium |
| TC12 | bookkeeper | reverses, resets or cancels the closing entry by hand | refused, the debt stays | unit test_reversed_by_hand |
| TC13 | bookkeeper with NL, BE and DE | closes the same quarter in each | 144, 138 and 128 to pay by SQL, VAT accounts zero, each its own lock date | unit test_a_quarter_each |
| TC14 | bookkeeper NL or BE | makes a Tax Closing by the server | refused, with the name of the return | unit test_refused_on_the_server |
| TC15 | user with one, two or three companies | opens the menu, chooses other companies | Tax Closings only when one of them closes there | unit test_menu, test_selected_companies |
| TC16 | bookkeeper | had closings before the Belgian or Dutch app | readable, blocks the same period, can be taken back | unit test_closed_before_belgium, test_closed_before_the_netherlands |
| TC17 | bookkeeper NL with a German VAT number | closes Germany | only the German VAT, tax lock date stays | unit test_foreign_vat_number |
| TC18 | shop in NL, BE and DE | sells to France with OSS | OSS VAT stays on its account in all three | unit test_one_stop_shop |
| TC19 | bookkeeper | closes a period that is not over; asks for a new closing while the period runs | refused, with the first day it can; the last day is left empty | unit test_period_that_is_not_over, test_running_period_is_not_proposed |
| NTC1 | bookkeeper | posts four quarters | VAT accounts zero; 1590 equals the filed amounts, both by SQL | unit test_a_year |
| NTC2 | bookkeeper | private use at 1d by hand | in the amount to pay | unit test_correction_by_hand |
| NTC3 | bookkeeper | 5d by hand; closed by hand before | no entry, a reason | unit test_books_and_return_differ, test_closed_by_hand |
| NTC4 | bookkeeper | resets, corrects, posts again | the old entry cancelled, the new amount | unit test_reset_and_post_again |
| NTC5 | bookkeeper | installs with posted returns, then presses Closing Entry | nothing changes until then | unit test_posted_before_this_module; by hand on an update of the released version |
| NTC6 | shop with OSS | both returns, in either order | two debts, each its own | unit test_with_the_one_stop_shop |
| NTC7 | KOR | 2a, 4a, 4b | only these are to be paid | unit test_small_businesses_scheme |
| NTC8 | bookkeeper | branch without a VAT number; reverses the entry by hand; resets in a locked year and posts again | one entry for both; refused; the debt equals the return, by SQL | unit test_a_branch |
| NTC9 | bookkeeper | posts a return for a period that is not over, also of a VAT group | refused | unit test_period_that_is_not_over, test_a_running_quarter |

## VAT group

`pan_l10n_nl_vat_group`.

| Id | Who | What | Expected | Covered |
|---|---|---|---|---|
| VG1 | bookkeeper with one company selected | makes the return | all members are on it | unit test_all_members_with_one_selected, test_the_screen_with_one_company |
| VG2 | bookkeeper with access to one | opens, updates, posts | named and refused | unit test_no_access_to_a_member |
| VG3 | bookkeeper | EU sales of two members | ICP lines per member, total equals 3b | unit test_icp_per_member |
| VG4 | invoicing | sells to a member | 0%, on no box | unit test_no_vat_between_members |
| VG5 | invoicing | VAT by hand between members; 0% after leaving | named on the return | unit test_vat_between_members_is_named, test_the_day_of_the_invoice_counts |
| VG6 | bookkeeper | a member joins, another leaves in the quarter | every entry on one return | unit test_joins_and_leaves_on_the_way, test_late_entry_of_who_left |
| VG7 | administrator | changes members of a posted period | refused | unit test_a_posted_return_does_not_change |
| VG8 | bookkeeper | closing entry of the group | debt at the main company, claim on the member, by SQL | unit test_closing_entry |
| VG9 | bookkeeper | company with a branch, before, in and after a group | the branch is on the return each time | unit test_branches_without_a_group |
| VG10 | bookkeeper | a member posts an own return for days that are on the posted return of the group | refused | unit test_a_period_once |
| VG11 | bookkeeper | fills in 123 as number of the return | refused, with an example | unit test_number_of_the_return |
| VG12 | read-only | opens the group | reads it, no buttons that change something | unit test_read_only_sees_the_group |

## One Stop Shop

`pan_accounting_oss`.

| Id | Who | What | Expected | Covered |
|---|---|---|---|---|
| OSS1 | bookkeeper | a quarter with goods and services to three countries, two rates | a line per country, kind and rate; total is the OSS VAT in the books | unit test_a_quarter |
| OSS2 | bookkeeper | Mark as Filed | VAT account empty, debt with due date and reference; the invoices are locked | unit test_the_entry_empties_the_vat_account, test_filed_does_not_change |
| OSS3 | bookkeeper | the bank pays in two parts | partially paid, then paid | unit test_paid_by_the_bank |
| OSS4 | bookkeeper | a credit note on an invoice of a filed quarter | correction of that quarter and country on the next return | unit test_credit_note_of_an_earlier_quarter |
| OSS5 | bookkeeper | an invoice comes late | correction, once | unit test_late_invoice |
| OSS6 | bookkeeper | credit note without its invoice | stopped until OSS Supply Date is filled in | unit test_supply_date |
| OSS7 | bookkeeper | a correction of more than three years ago | not on the return, a warning | unit test_more_than_three_years_ago |
| OSS8 | bookkeeper | sales in Swedish crowns, or books in crowns | rate of the last day of the quarter; exchange difference | unit test_rate_of_the_last_day, test_company_in_another_currency |
| OSS9 | shop | goes over 10,000 euros without OSS | a warning with the total and the invoices from there | unit test_threshold |
| OSS10 | bookkeeper | goods from a warehouse in Germany | part 2d, with the country they come from | unit test_other_warehouse |
| OSS11 | bookkeeper in NL | VAT return and OSS return of one quarter | together all VAT in the books; nothing in 3c | unit test_with_the_dutch_return_it_is_all_vat |
| OSS12 | who may only read; who only invoices | opens, files | reads, may not file; does not see returns | unit test_roles_and_companies |
| OSS13 | branch without, and with a VAT number | sells | on the return of the company; on its own return | unit test_branches |
| OSS14 | bookkeeper | files without a contact | the tax office of the settings | unit test_the_tax_office |

## Small businesses scheme

`pan_l10n_nl_kor`.

| Id | Who | What | Expected | Covered |
|---|---|---|---|---|
| KOR1 | bookkeeper | fills in the first day | invoices from that day without VAT, with the legal note; posted ones unchanged | unit test_sale_without_vat_from_the_first_day, test_nothing_changes_without_a_date |
| KOR2 | invoicing | goods and services to NL, DE, US | in the scheme; services abroad as before | unit test_which_sales |
| KOR3 | invoicing | VAT on an invoice by hand, another date, a copy of an old invoice | stopped with a message, one button corrects it | unit test_vat_by_hand_is_stopped, test_the_day_decides, test_draft_cancel_copy_and_fiscal_year |
| KOR4 | bookkeeper | a bill of 100.05 with 21% | 121.06 cost, nothing on 5b | unit test_vat_on_a_bill_is_cost |
| KOR5 | bookkeeper | bills from DE, US and reverse-charged in NL | 4b, 4a, 2a to pay; 5b zero; cost with VAT | unit test_reverse_charged_is_still_paid |
| KOR6 | bookkeeper | an asset, the bill of customs | the VAT is in the value; the whole bill is cost | unit test_an_asset_costs_its_vat, test_customs |
| KOR7 | bookkeeper | the quarter | "no VAT return to file", or ask for an incidentele aangifte | unit test_no_return_to_file, test_reverse_charged_is_still_paid |
| KOR8 | owner | 19,750 and then 500 | to-do near the limit; the 500 is stopped, then has 105 VAT | unit test_near_and_over_the_limit |
| KOR9 | owner | stops | VAT and deduction from the next day; back on 1 January two years later at the earliest | unit test_leaving |
| KOR10 | bookkeeper | credit notes over the first and the last day | the taxes of the invoice | unit test_credit_note_has_the_vat_of_its_invoice |
| KOR11 | shop with a branch | sells in both | one turnover, dates of the main company | unit test_branch |
| KOR12 | invoicing, read-only | posts; opens the overview | posts, no overview; sees it | unit test_roles |
| KOR13 | invoicing | an invoice without a tax during the scheme | stopped, one button corrects it, counted | unit test_sale_without_a_tax, test_what_may_be_without_a_tax |
| KOR14 | bookkeeper | the overview | amount and list of sales without a tax | unit test_overview_names_what_has_no_tax |

## Intrastat

IST: `pan_accounting_intrastat`. NIS: the CBS, `pan_l10n_nl_intrastat`.

| Id | Who | What | Expected | Covered |
|---|---|---|---|---|
| IST1 | bookkeeper | dispatches and arrivals of a month, several invoices, countries and products | grouped, weights, units and value as calculated apart and in SQL | unit TestIntrastat |
| IST2 | bookkeeper | the lines generated twice, with a line by hand | nothing double, the line by hand stays | unit TestIntrastat |
| IST3 | bookkeeper | a month without goods, then a late invoice | empty declaration; filled after Generate Lines | unit TestIntrastat |
| IST4 | bookkeeper | invoice in dollars; delivery costs; a discount line; 2.7 pieces | euros at the rate of the invoice; spread to the cent; goods get their part; 3 pieces | unit TestIntrastat |
| IST5 | bookkeeper | goods returned by a customer, to a vendor | the other declaration, nature 21, month of the credit note | unit TestIntrastat |
| IST6 | bookkeeper | lower price, not delivered, taken back in full, credit note without the goods | month of the invoice, without or with weight; line gone; stopped | unit TestIntrastat |
| IST7 | bookkeeper | the same from an order with deliveries and returns; dropshipping; down payment | recognised without filling in; not in Intrastat; only the goods count | unit TestIntrastatOrders |
| IST8 | bookkeeper | triangular sale, first and middle party; private person; Northern Ireland and Great Britain; Greece | VAT number of who gets the goods; left out; nature 12; only XI; EL number | unit TestIntrastat |
| IST9 | bookkeeper | product without code, weight, origin, unit; code of 6 digits; no transport mode; invalid VAT number | named with a link, Confirm stops where needed | unit TestIntrastat, by hand on the screen, 27-12-2026 |
| IST10 | bookkeeper | change a declaration that is done; back to draft; delete | refused; possible; possible after that | unit TestIntrastat |
| IST11 | bookkeeper | invoice and lower price after the month was declared, Correct | warning with the amount, new version with all lines, the old one stays | unit TestIntrastat |
| IST12 | bookkeeper | running total, other financial year, thresholds from several dates | by calendar year, the threshold that is valid | unit TestIntrastat |
| IST13 | invoicing, read-only, bookkeeper, administrator | open, generate, change a threshold | as their role allows | unit TestIntrastatRights |
| IST14 | bookkeeper | branch without and with its own VAT number; no access to the branch; other company | together; apart; refused with the name; not seen | unit TestIntrastatRights |
| IST15 | administrator | uninstall with a declaration that is done | declarations, lines and invoices stay | by hand, 27-12-2026 |
| NIS1 | bookkeeper | file for dispatches and arrivals | columns as in the CBS templates, whole kilos and euros, CBS country codes | unit TestDutchIntrastat |
| NIS2 | bookkeeper | empty month; company in another country | no file | unit TestDutchIntrastat |
| NIS3 | bookkeeper | earlier month changed by 24,999.99 and by 25,000 | not named; named | unit TestDutchIntrastat |
| NIS4 | bookkeeper | 3b next to dispatches with freight, no code, triangular sale, consumer, return | each difference with its reason, the sum fits | unit TestDutchIntrastat, by hand on the screen, 27-12-2026 |
| NIS5 | bookkeeper | 4b with goods and a service; a quarter with a price credit note in a later month | service named; no difference over the quarter | unit TestDutchIntrastat |
| NIS6 | read-only | compare | possible | unit TestDutchIntrastat |

## Closing a period and the year-end file

`pan_accounting_year_end`.

| Id | Who | What | Expected | Covered |
|---|---|---|---|---|
| YE1 | bookkeeper | a closing for a month, a quarter, a year from July, a first year of 18 months | the right dates; one closing per period | unit test_periods, test_year_from_july, test_long_first_year |
| YE2 | bookkeeper | draft entries, missing numbers, unmatched bank lines, a bank balance that is not that of the statement | each on its own check, with its items | unit test_draft_and_missing_number, test_bank |
| YE3 | bookkeeper | receivables without a contact, negative, overdue | each on its own check | unit test_receivables |
| YE4 | bookkeeper | result of last year not allocated; draft asset, depreciation, loan, deferral, foreign currency | each on its own check | unit test_allocation, test_assets, test_loan_and_deferral, test_foreign_currency |
| YE5 | bookkeeper | Reviewed, then something new comes in | To Review again | unit test_new_finding_opens_again |
| YE6 | administrator | closes with open checks, reopens | asked first; lock dates set and put back; reason in the log | unit test_close_and_reopen |
| YE7 | administrator | reopens under a hard lock, before a later closing, after a later lock date | refused, refused, the later date stays | unit test_reopen_under_the_hard_lock, test_reopen_order, test_reopen_leaves_a_later_lock |
| YE8 | bookkeeper | lock dates for sales and purchases | not touched | unit test_sale_and_purchase_locks_stay |
| YE9 | two administrators | close at once | one closes, the other hears it is closed | by hand with two connections, 27-12-2026 |
| YE10 | invoicing, read-only, other company | opens, decides, closes | only what the role may; nothing of another company | unit TestRights |
| YE11 | bookkeeper in NL | what is due, per month, quarter and year | the periods and dates of the tax office; filed is done | unit test_what_is_due, test_monthly_and_yearly |
| YE12 | accountant | turnover against the returns | difference per rubriek, with the entries that cause it | unit test_turnover_against_the_returns |
| YE13 | accountant | trial balance, equity, fixed assets, open items | equal to a query on the books | unit TestYearReports |
| YE14 | accountant | invoice of November, credited in February | open in December, gone at the end of the next year | unit test_credit_note_of_the_next_year |
| YE15 | accountant | trial balance and general ledger of the next year, before and after allocation, also after a long year | line for the result brought forward; accounts right | unit test_ledgers_before_and_after_allocation, test_ledgers_of_a_long_year |
| YE16 | accountant | company with a branch; two companies | together; refused when the years differ | unit test_branch, test_two_companies_with_other_years |
| YE17 | bookkeeper, 1440 and 390px | every screen, PDF, XLSX | readable, in Dutch | by hand, 27-12-2026 |
| YE18 | bookkeeper | return posted without the branch | found in the quarter; gone after reset, Update and Post | unit test_a_branch_on_no_return |
| YE19 | bookkeeper | branches with and without their own number | each return due once | unit test_what_a_branch_files |
| YE20 | bookkeeper in the KOR | quarters in the scheme, one with reverse-charged VAT, one partly in it | only the last two are asked | unit test_small_businesses_scheme |
| YE21 | accountant | VAT sheet of the main company, of the member, of both | each its own part, by hand | unit test_a_shared_return |
| YE22 | bookkeeper | Intrastat draft, confirmed, done, corrected | open until done | unit test_intrastat |
| YE23 | accountant | an asset is worth more since July | in Revaluation; next year in Opening | unit test_fixed_assets_worth_more |
| YE24 | accountant | the result allocated two years in a row, once for a part | the line has what is left, no line 999990, totals equal the books | unit test_allocation_two_years_in_a_row, test_equity_after_allocation |
| YE25 | bookkeeper | reverses a depreciation, a deferral, or the grouped deferral entry by hand | To Do on the checklist from the date of the reversal | unit test_assets, test_deferral_reversed_by_hand |
| YE26 | bookkeeper | posts a VAT return, does not make it final | stays open in Tax Returns Due and in the checklist | unit test_posted_is_not_filed |
| YE27 | read-only | clicks a VAT row in Tax Returns Due | the return, to read; a small window where there is none yet | unit test_reader_clicks_a_return |
| YE28 | bookkeeper | makes a new checklist, reviews it | checks after one button; who closes is named | unit test_a_new_checklist_shows_its_checks |
| YE29 | bookkeeper BE | what is due, per month and per quarter, listings, a correction | dates of the tax office; filed is done | unit TestBelgianYear |
| YE30 | bookkeeper with NL, BE and DE | Tax Returns Due and year-end file for all | each its own return; the comparison is about the Dutch company | unit TestThreeCountries |
| YE31 | accountant | year-end file with more than 200 rows in a list | the PDF has 200, how many more there are, and the totals of all; the XLSX has every row | unit test_long_lists |

## Closing, upgrading

| Id | Who | What | Expected | Covered |
|---|---|---|---|---|
| C1 | bookkeeper | bank lines in a closed month | refused, or on an open day | browser |
| C2 | administrator of accounting | sets lock dates without rights on Settings | set | unit TestBookkeeperMonth |
| C3 | administrator of Accounting | gives one user an exception to a lock date for an hour | that user can post there, others not, it ends by itself, it is in the log of the company | unit TestLockException, by hand on the screen, 27-12-2026 |
| C4 | administrator of Accounting | an exception to a period under the hard lock | refused | unit TestLockException |
| C5 | bookkeeper, invoicing only, who may only read, administrator of another company | adds or revokes an exception | refused | unit TestLockException |
| C6 | two people | book the same thing at once, with two connections | the second waits and looks again | unit TestWaitFor |
| C7 | a call from outside | sets a running loan or transfer, or a posted tax closing, back to draft; writes the link from an entry to its bill | refused | unit test_state_not_by_hand, test_origin_not_by_hand |
| C8 | user of one company | asks for the items or figures of another one in a window: depreciation, revaluation, Intrastat, KOR, returned collections, VAT group | refused | unit test_lines_of_another_company, test_items_of_another_company, test_running_total_of_another_company, test_turnover_of_another_company, test_payment_of_another_company, test_only_your_own_companies |
| U1 | administrator | upgrade after records were changed or deleted | changes stay, no error | unit test_upgrade |
| U2 | administrator | uninstall | the menus are back | unit test_upgrade |
| U3 | administrator | install in old books | nothing is depreciated by itself | unit test_upgrade |
| U4 | administrator | upgrade from the released 19.0.1.3.1 with books, audit files and a sheet mapping | an audit file that was made stays 3.2, a new one is 4.0 | by hand, 23-12-2026 |
| U5 | administrator | uninstall and install again | no error | by hand, 23-12-2026 |
| U6 | administrator | upgrade of a Dutch company with entries, changed taxes, a branch and foreign companies | what somebody changed, entries and returns stay; an activity names what was left | unit TestTaxesOfBefore |
| U7 | administrator | installs or upgrades, looks at the home screen | Accounting has our icon of now, also where an older one of ours was; one they chose or uploaded stays; Odoo's own is back after uninstalling | unit test_menu_icon |
| U8 | administrator | upgrades with a part payment and a changed bill on an order, and with old reminders | nothing changes; the order asks about the two lines | by hand, 27-12-2026 |
| U9 | administrator | upgrades a year of books with open work of every kind, from 19.0 and from the open pull request, twice | no entry, balance, return, lock date or setting changes; the second time changes nothing; the open work goes on | by script with SQL before and after, 27-12-2026 |
| U10 | somebody with API access | gives a new invoice or entry the link of a loan, a transfer, a deferral or a closing | refused; the button never takes back an invoice, or an entry of another company | unit TestFlowFields |
| U11 | the night jobs | find a record that somebody has open | the rest goes on; that one a few minutes later | unit test_locking |
