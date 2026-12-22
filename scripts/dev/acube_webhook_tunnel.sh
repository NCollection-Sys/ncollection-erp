#!/usr/bin/env bash
# =============================================================================
# acube_webhook_tunnel.sh: a TEMPORARY public address for A-Cube's sandbox webhooks, for the private stack of
# acube_sandbox_env.sh only. It needs the owner's approval each time: it is reachable from the whole internet.
#
#   scripts/dev/acube_webhook_tunnel.sh proxy    the restricted proxy only (nothing public)
#   scripts/dev/acube_webhook_tunnel.sh up       proxy + Cloudflare quick tunnel; prints the address
#   scripts/dev/acube_webhook_tunnel.sh down     removes both and proves that the address no longer answers
#
# What the internet can reach: POST /acubesba and POST /acubesbb, exactly. The proxy chooses the database and the Odoo
# path itself; everything else is a 404 that never reaches Odoo. The tunnel container shares a network with the proxy
# alone, so it cannot reach Odoo or Postgres even if it is taken over. No header is logged (the token is one).
# =============================================================================
set -euo pipefail
export MSYS_NO_PATHCONV=1
PROXY=nc_acube_hook TUNNEL=nc_acube_tunnel EDGE=nc_acube_edge
address() { docker logs "$TUNNEL" 2>&1 | grep -oE 'https://[a-z0-9-]+\.trycloudflare\.com' | head -1; }
case "${1:-}" in
  down)
    URL=$(address || true)
    for box in "$TUNNEL" "$PROXY"; do
      if docker inspect "$box" >/dev/null 2>&1; then docker rm -f "$box" >/dev/null; echo "removed $box"; fi
    done
    if docker network inspect "$EDGE" >/dev/null 2>&1; then docker network rm "$EDGE" >/dev/null; fi
    if [ -n "$URL" ]; then
      for path in /acubesba /acubesbb /; do
        echo "$path: HTTP $(curl -s -o /dev/null -m 15 -w '%{http_code}' -X POST "$URL$path" || true) (0 or 5xx = gone)"
      done
    fi
    exit 0 ;;
  proxy|up) ;;
  *) echo "usage: $0 proxy|up|down" >&2; exit 2 ;;
esac
docker inspect nc_acube_odoo >/dev/null 2>&1 || { echo "REFUSING: acube_sandbox_env.sh up first" >&2; exit 1; }
if ! docker network inspect "$EDGE" >/dev/null 2>&1; then docker network create "$EDGE" >/dev/null; fi
if ! docker inspect "$PROXY" >/dev/null 2>&1; then
  CONF=$(cat <<'NGINX'
log_format hook '$time_iso8601 from=$http_cf_connecting_ip $request_method $uri status=$status bytes=$request_length agent="$http_user_agent"';
limit_req_zone $server_name zone=hook:1m rate=20r/s;
server {
  listen 8080 default_server;
  server_tokens off;
  access_log /dev/stdout hook;
  client_max_body_size 64k;
  client_body_timeout 10s;
  resolver 127.0.0.11 valid=5s;
  proxy_http_version 1.1;
  proxy_pass_request_headers off;
  proxy_set_header Host nc-acube-webhook;
  proxy_set_header Content-Type application/json;
  proxy_set_header Content-Length $content_length;
  proxy_set_header X-NC-Webhook-Token $http_x_nc_webhook_token;
  proxy_hide_header Set-Cookie;
  set $odoo http://nc_acube_odoo:8069/ncollection/einvoice/callback/1;
  location / { return 404; }
  location = /acubesba {
    if ($request_method != POST) { return 404; }
    if ($is_args) { return 404; }
    limit_req zone=hook burst=60 nodelay;
    proxy_set_header X-Odoo-Database acubesba;
    proxy_pass $odoo;
  }
  location = /acubesbb {
    if ($request_method != POST) { return 404; }
    if ($is_args) { return 404; }
    limit_req zone=hook burst=60 nodelay;
    proxy_set_header X-Odoo-Database acubesbb;
    proxy_pass $odoo;
  }
}
NGINX
)
  docker create --name "$PROXY" --network nc_acube --memory 64m --security-opt no-new-privileges:true \
    -e HOOK_CONF="$CONF" nginx:1.30-alpine \
    sh -c 'printf "%s\n" "$HOOK_CONF" > /etc/nginx/conf.d/default.conf && exec nginx -g "daemon off;"' >/dev/null
  docker network connect "$EDGE" "$PROXY"
  docker start "$PROXY" >/dev/null
fi
if [ "$1" = proxy ]; then echo "proxy only; nothing is public"; exit 0; fi
if ! docker inspect "$TUNNEL" >/dev/null 2>&1; then
  docker run -d --name "$TUNNEL" --network "$EDGE" --memory 128m --cap-drop ALL --security-opt no-new-privileges:true \
    --read-only cloudflare/cloudflared:latest tunnel --no-autoupdate --url "http://$PROXY:8080" >/dev/null
fi
for _ in $(seq 40); do URL=$(address || true); [ -n "$URL" ] && break; sleep 1; done
[ -n "${URL:-}" ] || { echo "the tunnel gave no address; see: docker logs $TUNNEL" >&2; exit 1; }
echo "$URL"
