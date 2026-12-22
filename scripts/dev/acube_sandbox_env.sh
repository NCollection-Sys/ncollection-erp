#!/usr/bin/env bash
# =============================================================================
# acube_sandbox_env.sh: the PRIVATE stack of the A-Cube sandbox campaign (own Postgres, own Odoo with the einvoice job
# runner, both official validators, own network). It never touches the shared dev stack.
#
#   NC_OCA_DIR=<path to a built ./oca> scripts/dev/acube_sandbox_env.sh up
#   NC_ACUBE_SANDBOX_TENANTS=<database>=<TIN>,...  says which test database is which company (the login step writes the
#   server-side assignment from it and from A-Cube's own list)
#   scripts/dev/acube_sandbox_env.sh down          stops and removes ITS containers; the database volume is kept
#
# The A-Cube login is typed afterwards by its owner (never here):
#   docker exec -it nc_acube_odoo python3 /opt/nc-dev/acube_sandbox_login.py
# =============================================================================
set -euo pipefail
cd "$(dirname "$0")/../.."
export MSYS_NO_PATHCONV=1
ROOT=$(pwd -W 2>/dev/null || pwd)
NET=nc_acube
BOXES=(nc_acube_odoo nc_acube_validator nc_acube_validator_sb nc_acube_db)
# the login lives in a memory-only volume; this box keeps it mounted, so that a restart of Odoo does not ask again
KEEPER=nc_acube_login
if [ "${1:-}" = down ]; then
  for box in "${BOXES[@]}" "$KEEPER"; do docker rm -f "$box" >/dev/null 2>&1 && echo "removed $box" || true; done
  if docker volume inspect nc_acube_login >/dev/null 2>&1; then
    docker volume rm nc_acube_login >/dev/null || { echo "the login volume is still in use: nothing forgot it" >&2; exit 1; }
  fi
  exit 0
fi
[ "${1:-}" = up ] || { echo "usage: $0 up|down" >&2; exit 2; }
OCA=${NC_OCA_DIR:-$ROOT/oca}
[ -n "$(ls -A "$OCA" 2>/dev/null)" ] || { echo "REFUSING: no OCA modules in $OCA (set NC_OCA_DIR)" >&2; exit 1; }
docker image inspect nc-einvoice-validator:dev >/dev/null || { echo "REFUSING: make einvoice-validator-build first" >&2; exit 1; }
running() { [ "$(docker inspect -f '{{.State.Running}}' "$1" 2>/dev/null)" = true ]; }
if running nc_acube_odoo; then echo "already running"; exit 0; fi
docker network inspect "$NET" >/dev/null 2>&1 || docker network create "$NET" >/dev/null
# local test secrets of THIS stack, made once and kept beside its database (a new master key could not read old ones)
docker volume create nc_acube_keys >/dev/null
KEYS=$(docker run --rm -v nc_acube_keys:/k python:3.12-slim python3 -c "
import os, secrets
p = '/k/keys'
if not os.path.exists(p):
    open(p, 'w').write('\n'.join(secrets.token_urlsafe(48) for _ in range(2)))
print(open(p).read())")
SECRET=$(printf '%s\n' "$KEYS" | sed -n 1p) TOKEN=$(printf '%s\n' "$KEYS" | sed -n 2p)
export NC_EINVOICE_SECRET_KEY=$SECRET NC_EINVOICE_VALIDATOR_TOKEN=$TOKEN  # handed over by name: not on a command line
docker rm -f "${BOXES[@]}" >/dev/null 2>&1 || true
docker run -d --name nc_acube_db --network "$NET" -v nc_acube_pg:/var/lib/postgresql/data --memory 700m \
  -e POSTGRES_USER=odoo -e POSTGRES_PASSWORD=odoo -e POSTGRES_DB=postgres postgres:16 >/dev/null
validator() {  # <name> <rule set folder>
  docker run -d --name "$1" --network "$NET" --read-only --cap-drop ALL --security-opt no-new-privileges:true \
    --memory 512m --cpus 1 -e NC_EINVOICE_SPEC_VERSION=1.0.5 -e NC_EINVOICE_VALIDATOR_TOKEN \
    -v "$ROOT/custom_addons/ncollection_uae_einvoicing/resources/$2/1.0.5:/rules:ro" nc-einvoice-validator:dev >/dev/null
}
validator nc_acube_validator pint_ae
validator nc_acube_validator_sb pint_ae_sb
for _ in $(seq 30); do docker exec nc_acube_db pg_isready -U odoo -d postgres >/dev/null 2>&1 && break; sleep 1; done
if ! running "$KEEPER"; then
  docker rm -f "$KEEPER" >/dev/null 2>&1 || true
  docker volume create -o type=tmpfs -o device=tmpfs -o o=uid=100,gid=101,mode=0700,size=64k nc_acube_login >/dev/null
  docker run -d --name "$KEEPER" --network none --memory 32m --cap-drop ALL -v nc_acube_login:/run/nc-acube \
    postgres:16 sleep infinity >/dev/null
fi
# NC_ACUBE_ALLOW_PRODUCTION is deliberately absent: the production host cannot be reached from here
docker run -d --name nc_acube_odoo --network "$NET" --memory 1800m -p 127.0.0.1:8994:8069 \
  -v nc_acube_login:/run/nc-acube \
  -e HOST=nc_acube_db -e USER=odoo -e PASSWORD=odoo -e NC_EINVOICE_SECRET_KEY -e NC_EINVOICE_VALIDATOR_TOKEN \
  -e NC_EINVOICE_VALIDATOR_URL=http://nc_acube_validator:8090 \
  -e NC_EINVOICE_VALIDATOR_SB_URL=http://nc_acube_validator_sb:8090 \
  -e NC_ACUBE_ACCOUNT_FILE_SANDBOX=/run/nc-acube/sandbox.json \
  -e NC_ACUBE_BINDINGS_FILE_SANDBOX=/run/nc-acube/bindings.json \
  -e NC_ACUBE_SANDBOX_TENANTS="${NC_ACUBE_SANDBOX_TENANTS:-}" \
  -e NC_EINVOICE_RUNNER=1 -e ODOO_QUEUE_JOB_CHANNELS=root:2,root.einvoice:2 \
  -e ODOO_QUEUE_JOB_HOST=127.0.0.1 -e ODOO_QUEUE_JOB_PORT=8069 \
  -v "$ROOT/custom_addons:/mnt/extra-addons:ro" -v "$OCA:/mnt/oca-addons:ro" -v "$ROOT/scripts/dev:/opt/nc-dev:ro" \
  -v "$ROOT/config/odoo.conf:/etc/odoo/odoo.conf:ro" -v nc_acube_files:/var/lib/odoo odoo:19 \
  odoo -c /etc/odoo/odoo.conf --load=base,web,queue_job,ncollection_core,ncollection_uae_einvoicing \
  --workers=2 --max-cron-threads=0 --db-filter='^acubesb[ab]$' >/dev/null
echo "up: http://127.0.0.1:8994"
