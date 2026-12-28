#!/usr/bin/env bash
# A change to a module needs a higher manifest version, or no host runs -u
# and the change never reaches a database. BASE_REF: the branch to compare
# against (default origin/main).
set -euo pipefail
base="${BASE_REF:-origin/main}"
ver() { python3 -c "import ast,sys;print(ast.literal_eval(sys.stdin.read())['version'])"; }
status=0
for module in pan_accounting_prepare pan_accounting pan_l10n_nl_books pan_l10n_nl_books_pos l10n_nl_xaf_auditfile_export \
  pan_accounting_deferral pan_accounting_loan pan_accounting_bank_sync \
  pan_accounting_transfer pan_accounting_fiscal_category pan_accounting_statements \
  pan_accounting_direct_debit pan_accounting_currency_revaluation pan_accounting_consolidation \
  pan_accounting_oss pan_l10n_nl_kor pan_accounting_three_way_match \
  pan_accounting_tax_closing pan_l10n_nl_tax_closing pan_l10n_nl_vat_group \
  pan_accounting_year_end pan_accounting_partner_statement pan_accounting_asset_change \
  pan_accounting_budget_analytic pan_accounting_budget_purchase pan_accounting_budget_financial \
  pan_accounting_intrastat pan_l10n_nl_intrastat pan_accounting_netting \
  l10n_be_vat_reports pan_l10n_be_books account_statement_import_coda pan_l10n_be_coda; do
  git diff --quiet "$base" -- "$module" && { echo "$module unchanged."; continue; }
  new="$(ver < "$module/__manifest__.py")"
  old="$(git show "$base:$module/__manifest__.py" 2>/dev/null | ver 2>/dev/null || echo none)"
  [[ "$old" == none ]] && { echo "$module: new at $new."; continue; }
  if python3 -c "import sys;a,b=(tuple(map(int,v.split('.'))) for v in sys.argv[1:]);sys.exit(0 if b>a else 1)" "$old" "$new"; then
    echo "$module: $old -> $new."
  else
    echo "$module changed but its version did not go up ($old -> $new)."; status=1
  fi
done
exit $status
