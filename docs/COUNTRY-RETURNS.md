# A VAT return for another country: what can be used again

Read from the code on 27 December 2026. The return itself is not built. What a new one can use
already is under "What is there".

## What is there

- **The closing entry.** `pan_accounting_tax_closing` closes a VAT period for any country: VAT accounts to one
  amount, tax lock date, debt to the tax office. It has amounts per account, no form with grids.
- **It stays away from a company that has a return of its country.** `res.company._pan_country_returns()` says
  which: `{country code: (model of the return, its menu)}`. Belgium is in it, `pan_l10n_nl_tax_closing` adds the
  Netherlands, and a new return adds its own line there. It counts per company, when the app of the return is
  installed and the chart has tax grids of that country. A company with another chart, or with a foreign VAT
  number, keeps the tax closing for what the return does not do.
- **A return can use that entry.** `env["pan.tax.closing"]._pan_close(companies, date_from, date_to, amount=None,
  date_due=None)`: the first company files and pays, `amount` is what was filed (None: as booked), and the same
  call again books what changed. A return that knows its own items links to `pan.tax.closing` and overrides
  `_pan_by_return()` and `_pan_domain()`; `pan_l10n_nl_tax_closing` is the example. The Belgian return makes its
  own entry.
- **The list of returns that are due.** `res.company._pan_returns(date_from, date_to)` of
  `pan_accounting_year_end` gives the rows of Tax Returns Due and of the closing checklist. A return adds its
  rows there, with its deadline and whether it is filed. What has no record here, such as the Belgian listings,
  gets a `mark`: then the user presses Mark as Filed, kept in `pan.return.filed`.

## What to do for the return

The Dutch return sits on OCA's `l10n_nl_tax_statement`, whose model is Dutch: rubrieken in
code, columns `omzet` and `btw`. Released users have returns in it, so it stays. Another country
is better off with one neutral return that reads Community's own report definition of that country
(`account.report`, in every `l10n_*` module) than with a second copy of the Dutch one.

| Part of `pan_l10n_nl_books` | Again? | What to do |
|---|---|---|
| `odoo_tax_report.py`: Community's report definition to amounts per line | yes, the heart of it | Take the report as an argument. Add the engine `external` (amounts by hand), and the subformulas and carryover below |
| `up_to_date.py`: entries that changed since Update, invoices in draft | the idea | Compare the lines before and after; the list of drafts is neutral |
| `untaxed.py`: sales and bills without any tax | yes | The country is the only Dutch thing in it: `!= "NL"` becomes the fiscal country of the company |
| Entries from before the period that are on no return (`_pan_before`, `_pan_check_left_out`) | yes | Needs a neutral link from the entry to its return, now `l10n_nl_vat_statement_id` |
| A tax grid by hand, without a tax (`_pan_tagged_by_hand`) | not needed | A reader of `account.report` counts every item with the tag. The Dutch one does not, because of OCA |
| VAT without a grid of the country | yes | Country code as an argument, OSS stays an exception |
| Confirm before posting (`wizards/vat_confirm`), what was open is kept on the return | yes | Neutral, but for the model name |
| ICP lines per customer | half | Grouping per customer and the check on the VAT number are neutral. The tags and the kinds (goods, services, ABC) are per country |
| Whole euros, deadlines, sources (`filing.py`) | no | Rules of the Belastingdienst. The way of writing them down, a rule with its quote, is worth copying |
| Taxes and fiscal positions that are corrected (`account_chart_template.py`) | the mechanism | Only taxes that nobody changed, entries untouched, one to-do for the accountant. The tables are Dutch |
| XAF audit file | no | Dutch format |
| `account.move` asks for a VAT number, `service_or_goods.py` | mostly | The rule is European. The tax names are Dutch |

## What Belgium's definition asks beyond the Dutch one

Community's `l10n_be` has 20 aggregations, 6 external amounts and 30 tax tag expressions. New against
the Dutch report: `external` lines, `if_below(EUR(0))` with an amount that is carried over to the next
return (grids 81, 82, 83, 86, 87 and 88), and `if_above(EUR(0))` on two lines. The reader now refuses
an engine or a subformula that it does not know, by name, so it cannot give a wrong Belgian amount in silence.

## Advice

One module `pan_accounting_tax_return`: model, periods, states, lock, checks, the reader of
`account.report`, PDF and Excel. One small module per country for what the government adds: the file, the list of
customers, rounding, deadlines. The Dutch return stays as it is and compares itself with that reader, as it does now.

Written by Rutger's AI agent (Pantalytics), not reviewed by a human.
