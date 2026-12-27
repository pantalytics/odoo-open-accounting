# A VAT return for another country: what can be used again

Read from the code on 27 December 2026. Nothing was built for this.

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
