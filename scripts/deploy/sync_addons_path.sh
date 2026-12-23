#!/usr/bin/env bash
# sync_addons_path.sh - one source of truth for the addons path of a platform (REQ-007).
#
# A platform runs the same code in two processes with two config files: odoo.server.conf (web) and odoo.runner.conf
# (provisioning, module installation, upgrades). Their addons_path lines were maintained by hand. On 2026-12-21 the
# runner's lacked one OCA repository: Payroll could be licensed and shown but never installed.
#
# The release file config/odoo.prod.conf (checked against repos.yml by scripts/ci/invariants.py, R12) is the source;
# this script compares the addons_path line of every given config with it and, with --apply, replaces that ONE line.
#
#   scripts/deploy/sync_addons_path.sh <conf> [<conf>...]            # check only (default): exit 1 on any difference
#   scripts/deploy/sync_addons_path.sh --apply <conf> [<conf>...]    # back up each differing file, then fix the line
#
# NC_RELEASE_CONF overrides the source file. It prints paths only, never another line of a config (credentials), and
# restarts nothing: a changed runner config takes effect when that runner is restarted by the release procedure.
set -euo pipefail

apply=0
if [ "${1:-}" = "--apply" ]; then apply=1; shift; fi
[ $# -gt 0 ] || { echo "usage: $0 [--apply] <conf> [<conf>...]" >&2; exit 2; }
root="$(cd "$(dirname "$0")/../.." && pwd)"
source_conf="${NC_RELEASE_CONF:-$root/config/odoo.prod.conf}"

path_of() { tr -d '\r' < "$1" | sed -n 's/^[[:space:]]*addons_path[[:space:]]*=[[:space:]]*//p' | tr -d ' '; }
entries() { printf '%s\n' "$1" | tr ',' '\n' | sed '/^$/d' | sort -u; }

want="$(path_of "$source_conf")"
if [ -z "$want" ] || [ "$(printf '%s\n' "$want" | wc -l)" -ne 1 ]; then
    echo "FAIL $source_conf: expected exactly one addons_path line; refusing" >&2; exit 2
fi

rc=0
for conf in "$@"; do
    if [ ! -r "$conf" ]; then echo "FAIL $conf: not readable" >&2; rc=2; continue; fi
    have="$(path_of "$conf")"
    if [ -z "$have" ] || [ "$(printf '%s\n' "$have" | wc -l)" -ne 1 ]; then
        echo "FAIL $conf: expected exactly one addons_path line; refusing to edit" >&2; rc=2; continue
    fi
    if [ "$have" = "$want" ]; then echo "PASS $conf: addons_path matches the release"; continue; fi
    missing="$(comm -13 <(entries "$have") <(entries "$want") | paste -sd' ' -)"
    extra="$(comm -23 <(entries "$have") <(entries "$want") | paste -sd' ' -)"
    echo "DIFF $conf: missing [${missing}] extra [${extra}]"
    if [ "$apply" -eq 0 ]; then [ "$rc" -ne 0 ] || rc=1; continue; fi
    backup="$conf.bak-addons-$(date -u +%Y%m%dT%H%M%SZ)"
    cp -p "$conf" "$backup"
    work="$(mktemp "$conf.XXXXXX")"
    cp -p "$conf" "$work"                       # keeps owner and mode; the content is replaced below
    NC_WANT="$want" awk '/^[[:space:]]*addons_path[[:space:]]*=/ { print "addons_path = " ENVIRON["NC_WANT"]; next } { print }' \
        "$conf" > "$work"
    if [ "$(path_of "$work")" != "$want" ]; then
        rm -f "$work"; echo "FAIL $conf: the edit did not verify; the file is unchanged" >&2; rc=2; continue
    fi
    # written in place: these files are bind-mounted one by one, and a rename would leave the container on the old inode
    cat "$work" > "$conf"; rm -f "$work"
    echo "FIXED $conf (backup: $backup); restart its process through the release procedure"
done
exit "$rc"
