#!/usr/bin/env bash
# Close the public /queue_job/ routes in a LIVE nginx site file (a host whose site file is a rendered copy of
# nginx/conf.d/ncollection.prod.conf). Touches one file, never Odoo, never a database.
#   check    <site.conf>            exit 0 when the block is there, 1 when it is missing (read-only)
#   apply    <site.conf> <backup>   backup, insert the block, `nginx -t`, reload; any failure puts the old file back
#   rollback <site.conf> <backup>   the saved file back, `nginx -t`, reload
# <backup> is a directory that must not hold a copy of this site file yet: a backup is never overwritten.
set -euo pipefail
CMD="${1:-}"; SITE="${2:-}"; BK="${3:-}"
RELOAD="${NGINX_RELOAD:-systemctl reload nginx}"
die(){ echo "STOP: $*" >&2; exit 2; }
if [ ! -f "$SITE" ]; then die "no such site file: $SITE"; fi
has(){ grep -qE '^[[:space:]]*location \^~ /queue_job/ \{' "$SITE"; }
case "$CMD" in
check)
    if has; then echo "present: $SITE"; else echo "MISSING: $SITE"; exit 1; fi ;;
apply)
    if has; then echo "already present, nothing changed: $SITE"; exit 0; fi
    if [ -z "$BK" ]; then die "a backup directory is required"; fi
    if [ "$(grep -cE '^[[:space:]]*location /web/database \{' "$SITE")" != 1 ]; then die "expected exactly one /web/database block"; fi
    saved="$BK/$(basename "$SITE")"
    if [ -e "$saved" ]; then die "$saved exists (never overwrite a backup)"; fi
    mkdir -p "$BK"; cp -p "$SITE" "$saved"
    tmp="$(mktemp)"
    awk '{print} /^[[:space:]]*location \/web\/database \{/ {inside=1} inside && /^[[:space:]]*\}/ {inside=0
        print ""
        print "    # queue_job routes are auth=none: job runners call them on their own container, never through the edge."
        print "    location ^~ /queue_job/ {"; print "        return 403;"; print "    }"}' "$saved" > "$tmp"
    cat "$tmp" > "$SITE"; rm -f "$tmp"          # same inode, owner and mode
    if has && nginx -t 2>/dev/null && $RELOAD; then echo "applied: $SITE (saved: $saved)"
    else cat "$saved" > "$SITE"; nginx -t && $RELOAD; die "the new file was refused: the old one is back"; fi ;;
rollback)
    saved="$BK/$(basename "$SITE")"
    if [ ! -f "$saved" ]; then die "no saved copy: $saved"; fi
    cat "$saved" > "$SITE"; nginx -t; $RELOAD; echo "rolled back: $SITE" ;;
*) die "usage: $0 check|apply|rollback <site.conf> [<backup dir>]" ;;
esac
