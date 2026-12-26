#!/usr/bin/env bash
# Is /queue_job/ closed at every public edge, and is nothing else closed with it?
#
# queue_job's /queue_job/runjob, /queue_job/create_test_job ... are auth='none' and were answered publicly (2026-12-19).
# Private containers only: a stand-in "odoo" answers REACHED to every path behind the real nginx with, in turn, the dev
# config, the prod config, the custom-domain template and the edge agent's output. RED arm: the prod config WITHOUT the
# block must let the request through, or this test could not see the hole. Exit 0 = closed, 1 = open, 2 = harness problem.
#   usage: scripts/dev/nginx_queue_job_block_test.sh
set -u
ROOT="$(cd "$(dirname "$0")/../.." && { pwd -W 2>/dev/null || pwd; })"
N="ncnginxqj$$"; export MSYS_NO_PATHCONV=1
cleanup(){ docker rm -f "${N}_o" "${N}_red" "${N}_dev" "${N}_prod" "${N}_custom" "${N}_agent" >/dev/null 2>&1; docker volume rm "$N" >/dev/null 2>&1; docker network rm "$N" >/dev/null 2>&1; }
trap cleanup EXIT
docker network create "$N" >/dev/null && docker volume create "$N" >/dev/null || exit 2
docker run -d --name "${N}_o" --network "$N" --network-alias odoo --network-alias odoo-bus python:3.12-slim python -c "
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
class H(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b'REACHED')
    do_POST = do_GET
threading.Thread(target=ThreadingHTTPServer(('', 8072), H).serve_forever, daemon=True).start()
ThreadingHTTPServer(('', 8069), H).serve_forever()" >/dev/null || exit 2
# the configurations, rendered into the volume as /c/<name>/*.conf
docker run --rm -v "$ROOT:/r:ro" -v "$N:/c" python:3.12-slim python -c "
import re, sys, pathlib
sys.path.insert(0, '/r/scripts/edge')
import nc_edge_agent as agent
conf = pathlib.Path('/r/nginx/conf.d')
prod = (conf / 'ncollection.prod.conf').read_text().replace('\${DOMAIN}', 'edge.test')
open_prod, n = re.subn(r'    location \^~ /queue_job/ \{\n        return 403;\n    \}\n', '', prod)
assert n == 1, 'the prod config has no block to remove'
tpl = (pathlib.Path('/r/nginx/templates') / 'tenant-custom-domain.conf.j2').read_text()
tpl = tpl[tpl.index('server {'):].replace('{{ fqdn }}', 'custom.test')
platform = {'name': 'p', 'upstream': 'odoo', 'bus': 'odoo_bus', 'snippet_dir': '/etc/nginx/snippets', 'zone_prefix': ''}
try:
    edge = agent.render({'webroot': '/w', 'cert_dir': '/x'}, platform,
                        {'fqdn': 'agent.test', 'database': 'tenant'}, True)
except Exception as exc:
    sys.exit('cannot render the edge agent: %r' % exc)
edge = re.sub(r'ssl_certificate( +)[^;]+;', r'ssl_certificate\1/etc/letsencrypt/live/edge.test/fullchain.pem;', edge)
edge = re.sub(r'ssl_certificate_key [^;]+;', 'ssl_certificate_key /etc/letsencrypt/live/edge.test/privkey.pem;', edge)
common = 'map \$http_upgrade \$nc_edge_upgrade { default upgrade; \'\' close; }\n'
def put(name, **files):
    d = pathlib.Path('/c') / name; d.mkdir()
    for k, v in files.items(): (d / (k + '.conf')).write_text(v)
put('dev', a=(conf / 'ncollection.dev.conf').read_text())
put('prod', a=prod); put('red', a=open_prod)
put('custom', a=prod, b=tpl); put('agent', a=common + prod, b=edge)
" || exit 2
docker run --rm -v "$N:/c" alpine sh -c "apk add -q openssl >/dev/null 2>&1; for d in edge.test custom.test; do mkdir -p /c/le/live/\$d; \
  openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj /CN=\$d -keyout /c/le/live/\$d/privkey.pem -out /c/le/live/\$d/fullchain.pem 2>/dev/null; done" || exit 2
fail=0
edge(){ local fail=0  # edge <config> <scheme> <host> <expected for /queue_job/>
  docker rm -f "${N}_$1" >/dev/null 2>&1
  docker run -d --name "${N}_$1" --network "$N" -v "$N:/c:ro" -v "$ROOT/nginx/snippets:/etc/nginx/snippets:ro" nginx:1.27-alpine sh -c \
    "rm -f /etc/nginx/conf.d/*; cp /c/$1/*.conf /etc/nginx/conf.d/; mkdir -p /etc/letsencrypt; cp -r /c/le/live /etc/letsencrypt/; exec nginx -g 'daemon off;'" >/dev/null || exit 2
  local i=0; until docker exec "${N}_$1" curl -sk -o /dev/null --connect-to "::127.0.0.1:" "$2://$3/probe"; do i=$((i+1)); [ $i -gt 20 ] && { docker logs "${N}_$1"; exit 2; }; done
  ask(){ docker exec "$box" curl -sk --path-as-is -o /dev/null -w '%{http_code}' --connect-to "::127.0.0.1:" "$1"; }
  local p got box="${N}_$1"
  for p in "queue_job/runjob?db=x&job_uuid=0" "queue_job/create_test_job" "queue_job/" "//queue_job/runjob" "%71ueue_job/runjob" "web/../queue_job/runjob" "queue_job/xlsx/../runjob"; do
    got="$(ask "$2://$3/$p")"; [ "$got" = "$4" ] || { echo "FAIL $1: /$p answered $got, expected $4"; fail=1; }; done
  for p in "web/health" "web/login" "ncollection/einvoice/callback/1" "web/static/queue_job/x.js" "odoo/queue_job"; do
    got="$(ask "$2://$3/$p")"; [ "$got" = 200 ] || { echo "FAIL $1: /$p answered $got, must pass"; fail=1; }; done
  [ $fail = 0 ] && echo "$1: /queue_job/ -> $4, the rest passes"; return $fail; }
pids=()                 # the five edges are independent: side by side, each its own container
edge red https t1.edge.test 200 & pids+=($!)
edge dev http t1.localhost 403 & pids+=($!)
edge prod https t1.edge.test 403 & pids+=($!)
edge custom https custom.test 403 & pids+=($!)
edge agent https agent.test 403 & pids+=($!)
for pid in "${pids[@]}"; do wait "$pid" || fail=1; done
[ $fail = 0 ] && echo "PASS: /queue_job/ is closed at every edge, and the test sees the hole when it is open" || exit 1
