#!/usr/bin/env bash
# Tests of sync_addons_path.sh on throwaway files (no container, no network).
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"; t="$(mktemp -d)"; trap 'rm -rf "$t"' EXIT
export NC_RELEASE_CONF="$t/release.conf"
fail() { echo "FAIL: $1" >&2; exit 1; }
code() { local c=0; "$@" > "$t/out" 2>&1 || c=$?; echo "$c"; }
printf '[options]\naddons_path = /a,/b,/payroll\nworkers = 4\n' > "$t/release.conf"
printf '[options]\naddons_path = /a,/b\ndb_password = s3cret\nworkers = 0\n' > "$t/runner.conf"
cp "$t/release.conf" "$t/server.conf"; cp "$t/runner.conf" "$t/before"

[ "$(code bash "$here/sync_addons_path.sh" "$t/server.conf")" = 0 ] || fail "an equal path passes"
[ "$(code bash "$here/sync_addons_path.sh" "$t/server.conf" "$t/runner.conf")" = 1 ] || fail "a missing entry is reported"
grep -q 'missing \[/payroll\]' "$t/out" || fail "the missing entry is named"
if grep -q s3cret "$t/out"; then fail "another line of the config was printed"; fi
cmp -s "$t/before" "$t/runner.conf" || fail "check mode changed the file"
inode="$(stat -c %i "$t/runner.conf")"
[ "$(code bash "$here/sync_addons_path.sh" --apply "$t/runner.conf")" = 0 ] || fail "apply"
[ "$(stat -c %i "$t/runner.conf")" = "$inode" ] || fail "the inode changed: a bind mount would keep the old file"
[ "$(diff "$t/before" "$t/runner.conf" | grep -c '^>')" = 1 ] || fail "only one line may change"
cmp -s "$t/before" "$t"/runner.conf.bak-addons-* || fail "the backup is the previous file"
[ "$(code bash "$here/sync_addons_path.sh" --apply "$t/runner.conf")" = 0 ] || fail "second apply"
[ "$(find "$t" -name 'runner.conf.bak-*' | wc -l)" = 1 ] || fail "the second run is not a no-op"
printf '[options]\nworkers = 0\n' > "$t/none.conf"
[ "$(code bash "$here/sync_addons_path.sh" --apply "$t/none.conf")" = 2 ] || fail "a file without the line is refused"
[ "$(code bash "$here/sync_addons_path.sh" "$t/absent.conf")" = 2 ] || fail "an absent file is an error"
echo "sync_addons_path: all checks passed"
