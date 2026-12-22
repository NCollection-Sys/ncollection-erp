#!/usr/bin/env bash
# =============================================================================
# einvoice_sandbox_setup.sh: the two local test companies of the A-Cube sandbox campaign
# (docs/markdown/UAE_EINVOICING_ACUBE_SANDBOX.md). NO network call, NO credential, NO document.
#
#   scripts/dev/einvoice_sandbox_setup.sh <TIN A> <TIN B>     create or complete both (idempotent)
#   scripts/dev/einvoice_sandbox_setup.sh clean               drop both databases of this fixture, and only those
#
# Owns the databases acubesba and acubesbb. Refuses a database of that name that does not carry its marker.
# NC_SB_TRN_A / _B and NC_SB_NAME_A / _B: the VAT TRN and name A-Cube holds for each (it invents the TRN).
# NC_SB_ODOO / NC_SB_DB name other containers than the compose stack's (a worktree's own test container).
# =============================================================================
set -euo pipefail
cd "$(dirname "$0")/../.."
DC=(docker compose -f docker-compose.yml -f docker-compose.dev.yml)
ODOO=${NC_SB_ODOO:-$("${DC[@]}" ps -q odoo)}
DB=${NC_SB_DB:-$("${DC[@]}" ps -q db)}
MARK=einvoice-sandbox-fixture-v1
die() { echo "REFUSING: $*" >&2; exit 1; }
if [ -z "$ODOO" ] || [ -z "$DB" ]; then die "the stack is not running (make up)"; fi
sql() { docker exec -i "$DB" psql -U odoo -d "$1" -v ON_ERROR_STOP=1 -tAc "$2" </dev/null; }
exists() { [ "$(sql postgres "SELECT 1 FROM pg_database WHERE datname='$1'")" = 1 ]; }
ours() { [ "$(sql "$1" "SELECT value FROM ir_config_parameter WHERE key='ncollection.einvoice.sandbox.fixture'" 2>/dev/null)" = "$MARK" ]; }

if [ "${1:-}" = clean ]; then
  for d in acubesba acubesbb; do
    exists "$d" || continue
    ours "$d" || die "$d does not carry this fixture's marker; nothing dropped"
    docker exec "$DB" dropdb -U odoo --force "$d" && echo "dropped $d"
  done
  exit 0
fi
A=${1:-} B=${2:-}
for t in "$A" "$B"; do
  [[ "$t" =~ ^1[0-9]{9}$ ]] || die "a TIN is 10 digits starting with 1 (usage: $0 <TIN A> <TIN B>)"
  case "$t" in 1404*|1204*|1405*|1406*) die "$t: A-Cube uses 1404 / 1204 / 1405 / 1406 to simulate faults";; esac
done
[ "$A" != "$B" ] || die "the two TINs must differ"

# the image's entrypoint hands over the database connection; docker exec bypasses it. Never printed.
# shellcheck disable=SC2016
ODOO_RUN='exec odoo "$@" -c /etc/odoo/odoo.conf --db_host="${HOST:-db}" --db_port="${PORT:-5432}" --db_user="${USER:-odoo}" --db_password="${PASSWORD:-}" --no-http'
tenant() {  # tenant <db> <tin> <name> <other tin> <other name> <trn> <other trn>
  local log; log=$(mktemp)
  if ! exists "$1"; then
    echo "== $1: installing"
    docker exec "$DB" createdb -U odoo "$1"
    if ! docker exec "$ODOO" sh -c "$ODOO_RUN" sh -d "$1" -i ncollection_uae_einvoicing_acube --without-demo=True \
        --max-cron-threads=0 --stop-after-init >"$log" 2>&1; then
      tail -20 "$log" >&2; docker exec "$DB" dropdb -U odoo --force "$1"; die "the installation on $1 failed"
    fi
    if ! bash scripts/dev/assert_odoo_setup.sh "$log" "installing e-invoicing on $1"; then
      docker exec "$DB" dropdb -U odoo --force "$1"; exit 1
    fi
    if ! sql "$1" "INSERT INTO ir_config_parameter (key, value) VALUES ('ncollection.einvoice.sandbox.fixture', '$MARK')" >/dev/null; then
      docker exec "$DB" dropdb -U odoo --force "$1"; die "$1 could not be marked as this fixture"
    fi
  fi
  ours "$1" || die "$1 exists and is not this fixture"
  echo "== $1: $3, TIN $2"
  if ! docker exec -i -e NC_SB_TIN="$2" -e NC_SB_OTHER_TIN="$4" -e NC_SB_NAME="$3" -e NC_SB_OTHER_NAME="$5" -e NC_SB_TRN="$6" -e NC_SB_OTHER_TRN="$7" -e NC_SB_MARK="$MARK" \
      "$ODOO" sh -c "$ODOO_RUN" sh shell -d "$1" --log-level=error < scripts/dev/einvoice_sandbox_seed.py >"$log" 2>&1 \
      || ! grep -q '^SB TODO A-Cube login' "$log"; then
    tail -25 "$log" >&2; rm -f "$log"; die "the master data of $1 could not be completed"
  fi
  sed -n 's/^SB /   /p' "$log"; rm -f "$log"
}
NAME_A=${NC_SB_NAME_A:-Sandbox Company A LLC} NAME_B=${NC_SB_NAME_B:-Sandbox Company B LLC}
tenant acubesba "$A" "$NAME_A" "$B" "$NAME_B" "${NC_SB_TRN_A:-}" "${NC_SB_TRN_B:-}"
tenant acubesbb "$B" "$NAME_B" "$A" "$NAME_A" "${NC_SB_TRN_B:-}" "${NC_SB_TRN_A:-}"
