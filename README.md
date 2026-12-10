# Dutch Bookkeeping for Odoo Community (`pan_l10n_nl_books`)

Keep the books of a Dutch company in Odoo 19 Community instead of Exact:
the VAT return (btw-aangifte, rubrieken 1a to 5g), the ICP declaration
(opgaaf intracommunautaire prestaties) and the XAF audit file, plus a general
ledger and a trial balance. Everything sits under Invoicing > Reporting >
Netherlands.

> **To be checked by an accountant.** Nothing in this repository has been
> reviewed by an accountant yet. Do not file a return with it until one has
> signed off a release (see "Open fiscal questions").

## What it does

- **VAT return.** Pick a period, press Update: every rubriek with its turnover
  and VAT, from the Dutch tax tags Odoo's own `l10n_nl` chart puts on each
  journal item. Next to the exact amounts, the amounts to type into Mijn
  Belastingdienst Zakelijk, in whole euros. Post locks the entries in the
  period; Reset to draft unlocks them.
- **ICP declaration.** A tab on the same return: per EU customer the VAT
  number and the goods, services and simplified ABC supplies of the period,
  with the date the declaration is due.
- **Before you file.** A list on the return of what to fix first: ICP lines
  that do not add up to rubriek 3b, an EU customer without a VAT number, a
  customer outside the EU, VAT on a tax with no Dutch rubriek, an amount in
  5d to 5f.
- **Compare with Odoo.** A tab on the return: per rubriek our amount next to
  the one Odoo's own Dutch tax report gives for the same company and period,
  and the difference. For running the module in shadow before anyone files
  with it; see [docs/shadow-run.md](docs/shadow-run.md). In Community this
  module evaluates Odoo's report definition itself; with Enterprise's
  `account_reports` installed, Odoo's engine computes it.
- **XAF audit file.** XML Auditfile Financieel 3.2, validated against the
  official schema on export, for the accountant or the Belastingdienst.
- **General ledger and trial balance**, from OCA's `account_financial_report`.

## What the OCA covered, and what this repository adds

| Piece | Source | Notes |
|---|---|---|
| VAT return screen, rubrieken 1a to 5g, posting and locking | OCA `l10n_nl_tax_statement` 19.0 (AGPL-3) | Dependency, unchanged |
| General ledger, trial balance, aged balance | OCA `account_financial_report` 19.0 (AGPL-3) | Dependency, unchanged; needs `date_range` (OCA/server-ux) and `report_xlsx` (OCA/reporting-engine) |
| XAF 3.2 audit file | OCA `l10n_nl_xaf_auditfile_export` 18.0 (AGPL-3) | **No 19.0 port upstream.** Ported here in `l10n_nl_xaf_auditfile_export/`, OCA licence and authors kept. Two changes for 19.0: the QWeb streaming renderer (`_render_iterall`) and `PREFETCH_MAX` from `odoo.tools.constants`. All 11 OCA tests pass. Meant to go back upstream as the 19.0 migration |
| ICP declaration | OCA `l10n_nl_tax_statement_icp` 18.0 has one, **no 19.0 port** | Built here instead (LGPL-3). OCA's splits goods from services by product type and tax name; Odoo 19's `l10n_nl` already tags rubriek 3b as `3bg` goods, `3bs` services and `3bt` ABC, so this one reads those tags |
| Whole euros, ICP deadline, checks before filing, menu | Not in the OCA | Built here (LGPL-3) |
| Fix: Reset to draft left entries linked | Bug in OCA `l10n_nl_tax_statement` 19.0.1.1.0 | Its `reset()` clears the link on journal items with SQL but not on the entries, so the next Update found nothing. Worked around in `pan_l10n_nl_books`; to report upstream |

Not here and not in the OCA for 19.0: filing straight to the Belastingdienst
(SBR/Digipoort), the KOR, OSS returns, the RGS chart mapping, and
`l10n_nl_tax_statement_date_range`.

## Where each rule comes from

The rules are in `pan_l10n_nl_books/models/filing.py`, each with its quote:

- [BTW] *Toelichting bij de btw-aangifte (omzetbelasting) 2026, voor
  ondernemers in Nederland*, Belastingdienst, October 2026
  ([pdf](https://download.belastingdienst.nl/belastingdienst/docs/toelichting_bij_btw_aangifte_ob0731t63fd.pdf)).
- [ICP] *Toelichting bij de opgaaf intracommunautaire prestaties (ICP) 2026,
  voor ondernemers in Nederland*, Belastingdienst, June 2026
  ([pdf](https://download.belastingdienst.nl/belastingdienst/docs/toelichting-digitale-opgaaf-intracomm-pres-ob1291t62fd.pdf)).
- The mapping of taxes to rubrieken is Odoo's own `l10n_nl` (LGPL-3,
  `data/account_tax_report_data.xml` and `data/template/account.tax-nl.csv`),
  unchanged.

| Rule | Source |
|---|---|
| Amounts on the return in whole euros, "in uw voordeel" | [BTW] "Bedragen afronden" |
| 5a and 5c are sums; the Belastingdienst program adds them up | [BTW] "Totaal te betalen of terug te vragen" |
| ICP total equals rubriek 3b of the same period | [ICP] "3 Gegevens ICP", Let op |
| ICP needs the customer's valid VAT number from another EU country | [BTW] question 3b, [ICP] "0%-tarief bij intracommunautaire leveringen" |
| Northern Ireland (XI) counts as EU for goods | [ICP] "Zakendoen met het Verenigd Koninkrijk" |
| ICP due within one month after the period | [ICP] "Uiterste inzenddatum" |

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

## Open fiscal questions (for the accountant)

1. Is the whole-euro rounding above what "in uw voordeel" allows, also for
   negative amounts and for turnover?
2. Rubrieken 5d, 5e and 5f: the 2026 Toelichting does not explain them, OCA
   still has them, and OCA's "5g" is 5c + 5d while Odoo's tax report computes
   5c - 5d - 5e - 5f. Which is right, and should 5d (the old KOR reduction)
   still exist? OCA also counts 5d to 5f with the opposite sign of Odoo's
   report (`tests/test_compare.py`, `test_5g_differs`).
3. Is Odoo's `3bt` tax ("A-B-C supply chain transactions within the EU",
   0% EX EU T) the simplified ABC scheme that goes at ICP question 3b, or
   the general rules that go at 3a?
4. Services in the period performed: is the invoice date good enough for our
   customers, or do we need a performance date?
5. Purchases from outside the EU (4a) and reverse-charge purchases (2a): do
   Odoo's templates put the right amounts in both the rubriek and 5b?
6. Monthly ICP when goods exceed EUR 50,000 a quarter ([ICP] "Opgaaf ICP per
   kwartaal"): the return does not warn about it yet.
7. Is the XAF 3.2 file as exported accepted by the accountant's software
   (OCA notes Unit4 wants `docRef` of at most 35 characters)?

## Licence

`pan_l10n_nl_books` is LGPL-3. It depends on AGPL-3 OCA modules, and
`l10n_nl_xaf_auditfile_export/` here is AGPL-3 (OCA's). A database running
them together runs AGPL code; whether the store may offer the bundle as is
is a question for whoever decides licensing. Odoo Enterprise's code was not
used.

## Tests

```bash
tools/ci_test.sh          # Docker: odoo:19.0 + postgres:16, OCA at tools/oca.txt
ODOO_SRC=~/odoo ODOO_PYTHON=~/venv/bin/python OCA_DIR=~/oca19 tools/ci_test.sh   # a local Odoo
ruff check . && ruff format --check .
```

The test books a quarter on Odoo's real Dutch chart (sales at 21% and 9%, a
credit note, goods and services to EU customers, a Dutch bill and an intra-EU
purchase, and one invoice outside the period) and checks every rubriek, the
whole-euro amounts, the ICP lines, the checks and an XAF export of the same
entries. `tests/test_compare.py` books a period (21%, 9%, a credit note, EU
goods and services, a reverse-charge and a non-EU purchase) and checks that
Compare with Odoo finds every rubriek equal, that it shows 5d, 5e and 5g apart
once they carry an amount, and that it writes no journal entry. The OCA commits CI installs are pinned in `tools/oca.txt`.
