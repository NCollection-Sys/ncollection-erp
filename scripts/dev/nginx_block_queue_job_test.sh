#!/usr/bin/env bash
# Does scripts/deploy/nginx_block_queue_job.sh change a live site file safely? One container, no network, no real host.
# Two site files as on a host with two platforms: the rendered prod config of each domain WITHOUT the block, side by side.
#   usage: scripts/dev/nginx_block_queue_job_test.sh        exit 0 = pass
set -u
ROOT="$(cd "$(dirname "$0")/../.." && { pwd -W 2>/dev/null || pwd; })"; export MSYS_NO_PATHCONV=1
docker run --rm -i --network none -v "$ROOT:/r:ro" --add-host odoo:127.0.0.1 --add-host odoo-bus:127.0.0.1 --add-host odoo2:127.0.0.1 \
  nginx:1.27 bash -s <<'IN'
set -u
T=/r/scripts/deploy/nginx_block_queue_job.sh; C=/etc/nginx/conf.d; fail=0; export NGINX_RELOAD="nginx -s reload"
ok(){ if eval "$2"; then echo "ok    $1"; else echo "FAIL  $1"; fail=1; fi; }
rm -f $C/*; cp -r /r/nginx/snippets /etc/nginx/ 2>/dev/null
for d in one.test two.test; do mkdir -p /etc/letsencrypt/live/$d
  openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj /CN=$d -keyout /etc/letsencrypt/live/$d/privkey.pem -out /etc/letsencrypt/live/$d/fullchain.pem 2>/dev/null
  sed "s/\${DOMAIN}/$d/g" /r/nginx/conf.d/ncollection.prod.conf | awk '/location \^~ \/queue_job\/ \{/{skip=1} !skip{print} skip&&/^[[:space:]]*\}/{skip=0}' > $C/$d.conf; done
# the second platform names its own upstreams, maps and zones, or nginx refuses the pair
sed -i -E 's/\bodoo_bus\b/two_bus/g; s/upstream odoo\b/upstream two_app/; s#http://odoo;#http://two_app;#g; s/(zone=)([a-z_]+)/\1two_\2/g; s/\$nc_/$two_/g; s/ default_server//g; /^[[:space:]]*(resolver|server_tokens|client_max_body_size|gzip[a-z_]*) /{/^[a-z]/d}' $C/two.test.conf
nginx -t 2>/tmp/e || { cat /tmp/e; exit 2; }
nginx 2>/dev/null >/dev/null; H(){ curl -sk -o /dev/null -w '%{http_code}' --resolve "$1:443:127.0.0.1" "https://$1$2"; }
sha256sum $C/*.conf > /tmp/before
for d in one.test two.test; do
  ok "$d: missing is reported" "! bash $T check $C/$d.conf >/dev/null"
  ok "$d: open before" "[ \"\$(H a.$d /queue_job/runjob)\" != 403 ]"
  ok "$d: applied" "bash $T apply $C/$d.conf /bk/$d"
  sleep 1
  ok "$d: closed after" "[ \"\$(H a.$d /queue_job/runjob)\" = 403 ]"
  ok "$d: the login still reaches the upstream" "[ \"\$(H a.$d /web/login)\" = 502 ]"
  ok "$d: a second run changes nothing" "bash $T apply $C/$d.conf /bk/$d | grep -q 'nothing changed'"
done
bash $T rollback $C/one.test.conf /bk/one.test; sleep 1
ok "rollback restores the exact file" "grep one.test /tmp/before | sha256sum -c --status"
ok "the other platform keeps its block" "[ \"\$(H a.two.test /queue_job/runjob)\" = 403 ]"
ok "a backup is never overwritten" "! bash $T apply $C/one.test.conf /bk/one.test 2>/dev/null"
# nginx refuses (a broken neighbour): the old file must come back
echo 'broken {' > $C/zz.conf
bash $T apply $C/one.test.conf /bk/again >/dev/null 2>&1
ok "a refused change puts the old file back" "grep one.test /tmp/before | sha256sum -c --status"
exit $fail
IN
