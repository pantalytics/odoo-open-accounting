#!/usr/bin/env bash
# Install the modules of this repository in a fresh database and run their
# tests, on a real Odoo Community of the manifest's series, with the OCA
# dependencies at the commits in tools/oca.txt. With Sales, Purchase and Point of Sale, for
# the tests of orders.
#
# Default: Docker (the official odoo:<series> image and postgres:16), the
# same in CI and on a laptop. With ODOO_SRC set (a checkout of odoo/odoo) it
# runs that Odoo instead, against the Postgres in DB_HOST/DB_USER/DB_PASSWORD
# (defaults localhost/odoo/odoo); ODOO_PYTHON picks its interpreter.
# ODOO_IMAGE is another image, and ODOO_PYTHON another Python: both need requirements.txt.
# OCA_DIR reuses existing clones (one folder per repository) instead of
# fetching them.
set -euo pipefail
here="$(cd "$(dirname "$0")/.." && pwd)"
series="$(python3 -c "import ast;print('.'.join(ast.literal_eval(open('$here/pan_l10n_nl_books/__manifest__.py').read())['version'].split('.')[:2]))")"
modules="sale,purchase,pan_accounting_prepare,pan_accounting,pan_l10n_nl_books,pan_l10n_nl_books_pos"
modules+=",pan_accounting_deferral,pan_accounting_loan,pan_accounting_bank_sync"
modules+=",pan_accounting_transfer,pan_accounting_fiscal_category,pan_accounting_statements"
modules+=",pan_accounting_direct_debit,pan_accounting_currency_revaluation,pan_accounting_consolidation,pan_accounting_oss,pan_l10n_nl_kor"
modules+=",purchase_stock,pan_accounting_three_way_match"
modules+=",l10n_be,l10n_de,pan_accounting_tax_closing,pan_l10n_nl_tax_closing,pan_l10n_nl_vat_group"
modules+=",pan_accounting_year_end,pan_accounting_partner_statement,pan_accounting_asset_change"
modules+=",pan_accounting_budget_analytic,pan_accounting_budget_purchase,pan_accounting_budget_financial"
tags="/pan_accounting,/pan_l10n_nl_books,/pan_l10n_nl_books_pos,/l10n_nl_xaf_auditfile_export"
tags+=",/pan_accounting_deferral,/pan_accounting_loan,/pan_accounting_bank_sync"
tags+=",/pan_accounting_transfer,/pan_accounting_fiscal_category,/pan_accounting_statements"
tags+=",/pan_accounting_direct_debit,/pan_accounting_currency_revaluation,/pan_accounting_consolidation,/pan_accounting_oss,/pan_l10n_nl_kor"
tags+=",/pan_accounting_three_way_match"
tags+=",/pan_accounting_tax_closing,/pan_l10n_nl_tax_closing,/pan_l10n_nl_vat_group"
tags+=",/pan_accounting_year_end,/pan_accounting_partner_statement,/pan_accounting_asset_change"
tags+=",/pan_accounting_budget_analytic,/pan_accounting_budget_purchase,/pan_accounting_budget_financial"
modules+=",stock_dropshipping,pan_accounting_intrastat,pan_l10n_nl_intrastat"
tags+=",/pan_accounting_intrastat,/pan_l10n_nl_intrastat"
modules+=",pan_accounting_netting,currency_rate_update"
tags+=",/pan_accounting_netting"
modules+=",l10n_be_vat_reports,pan_l10n_be_books,account_statement_import_coda"
tags+=",/l10n_be_vat_reports,/pan_l10n_be_books,/account_statement_import_coda,/pan_l10n_be_coda"
work="$(mktemp -d)"
log="$work/odoo.log"
db="nlbooks_ci_$$"
net="nlbooks-ci-$$"
cleanup() {
  if [[ -n "${ODOO_SRC:-}" ]]; then
    PGPASSWORD="${DB_PASSWORD:-odoo}" dropdb --if-exists -h "${DB_HOST:-localhost}" -U "${DB_USER:-odoo}" "$db" 2>/dev/null || true
  else
    docker rm -f "$net-db" >/dev/null 2>&1 || true
    docker network rm "$net" >/dev/null 2>&1 || true
  fi
  rm -rf "$work"
}
trap cleanup EXIT

# The OCA repositories, at the pinned commits.
oca_paths=()
while read -r repo branch commit; do
  [[ -z "$repo" || "$repo" == \#* ]] && continue
  if [[ -n "${OCA_DIR:-}" && -d "$OCA_DIR/$repo" ]]; then
    oca_paths+=("$OCA_DIR/$repo")
    continue
  fi
  git clone -q --branch "$branch" "https://github.com/OCA/$repo.git" "$work/oca/$repo"
  git -C "$work/oca/$repo" checkout -q "$commit"
  oca_paths+=("$work/oca/$repo")
done < "$here/tools/oca.txt"

args=(--test-enable --test-tags="$tags" --without-demo=all --stop-after-init --log-level=test -i "$modules")

if [[ -n "${ODOO_SRC:-}" ]]; then
  addons="$ODOO_SRC/addons,$(IFS=,; echo "${oca_paths[*]}"),$here"
  (cd "$ODOO_SRC" && "${ODOO_PYTHON:-python3}" odoo-bin -d "$db" \
    --db_host="${DB_HOST:-localhost}" --db_user="${DB_USER:-odoo}" --db_password="${DB_PASSWORD:-odoo}" \
    --http-port="${HTTP_PORT:-18569}" --addons-path="$addons" "${args[@]}") 2>&1 | tee "$log"
else
  image="${ODOO_IMAGE:-}"
  if [[ -z "$image" ]]; then
    image="odoo-open-accounting-ci:$series"
    docker build -q -t "$image" -f - "$here" >/dev/null <<DOCKERFILE
FROM odoo:$series
USER root
COPY requirements.txt /tmp/requirements.txt
RUN pip3 install --break-system-packages --no-cache-dir -r /tmp/requirements.txt
USER odoo
DOCKERFILE
  fi
  docker network create "$net" >/dev/null
  docker run -d --name "$net-db" --network "$net" \
    -e POSTGRES_USER=odoo -e POSTGRES_PASSWORD=odoo -e POSTGRES_DB=postgres "${PG_IMAGE:-postgres:16}" >/dev/null
  for _ in $(seq 1 30); do docker exec "$net-db" pg_isready -U odoo >/dev/null 2>&1 && break; sleep 1; done
  mounts=(-v "$here:/mnt/repo:ro")
  container_paths="/usr/lib/python3/dist-packages/odoo/addons"
  for path in "${oca_paths[@]}"; do
    name="$(basename "$path")"
    mounts+=(-v "$path:/mnt/oca/$name:ro")
    container_paths+=",/mnt/oca/$name"
  done
  docker run --rm --network "$net" "${mounts[@]}" \
    -e HOST="$net-db" -e USER=odoo -e PASSWORD=odoo "$image" \
    odoo -d "$db" --addons-path="$container_paths,/mnt/repo" "${args[@]}" 2>&1 | tee "$log"
fi

summary="$(grep -E "[0-9]+ failed, [0-9]+ error\(s\) of [0-9]+ tests" "$log" | tail -1 || true)"
echo "summary: ${summary:-none}"
[[ -n "$summary" ]] || { echo "No test summary: the tests did not run."; exit 1; }
[[ "$summary" =~ \ 0\ failed,\ 0\ error ]] || exit 1
[[ ! "$summary" =~ of\ 0\ tests ]] || { echo "Zero tests ran."; exit 1; }
