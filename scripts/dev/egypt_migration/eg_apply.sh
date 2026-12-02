#!/bin/bash
# Production apply of the Egyptian accounting rebuild for ONE tenant (rehearsed). Usage: eg_apply.sh <db> <pg> <oc> <src> <etc> <net> <stopcontainers...>
set -u; d=$1; pg=$2; oc=$3; src=$4; etc=$5; net=$6; shift 6; STOP="$*"; A=${d}_archive_20261203
die(){ echo "ABORT: $*"; exit 1; }
q(){ docker exec -i $pg psql -U odoo -d "$1" -At; }
[ "$(q $d < /root/eg_bal.sql | md5sum)" = "$(q $A < /root/eg_bal.sql | md5sum)" ] || die "live books differ from the archive: take a new archive"
[ "$(docker exec $pg psql -U odoo -d $d -Atc 'select count(*)||max(write_date)::text from account_move')" = "$(docker exec $pg psql -U odoo -d $A -Atc 'select count(*)||max(write_date)::text from account_move')" ] || die "moves changed since the archive"
POS=$(docker exec $pg psql -U odoo -d $d -Atc "select coalesce(json_agg(name),'[]') from pos_config" 2>/dev/null || echo '[]')
JRN=$(docker exec $pg psql -U odoo -d $d -Atc "select coalesce(json_agg(json_build_object('code',code,'type',type,'name',name->>'en_US')),'[]') from account_journal where type in ('bank','cash')")
docker inspect $oc --format '{{range .Config.Env}}{{println .}}{{end}}' | grep -v '^PATH=' | grep . > /root/.eg.env; chmod 600 /root/.eg.env
RUN="docker run --rm -i --volumes-from $oc --network $net -v /root/${d}_extract.json:/tmp/x.json:ro --env-file /root/.eg.env"
L=/root/egapply_$d.log; date -u +"start %FT%TZ" > $L
docker stop -t 60 $STOP >/dev/null || die stop
$RUN -e NC_EG_CLEAR_CONFIRM=$d odoo:19 odoo shell -c /etc/odoo/odoo.server.conf -d $d --no-http --log-level=warn < /root/eg_clear.py >> $L 2>&1
grep -q "^CLEARED .*left_moves=0 left_payments=0" $L || { docker start $STOP; die "clear failed (see $L) - restore from the archive dump"; }
$RUN odoo:19 odoo -c /etc/odoo/odoo.server.conf -d $d --db-filter="^$d\$" -i l10n_eg --stop-after-init --no-http --workers=0 --max-cron-threads=0 >> $L 2>&1 || { docker start $STOP; die "l10n_eg install failed"; }
$RUN -e NC_LOC_CHART=eg -e NC_LOC_CURRENCY=EGP -e NC_LOC_COUNTRY=EG odoo:19 odoo shell -c /etc/odoo/odoo.server.conf -d $d --no-http --log-level=warn < $src/custom_addons/ncollection_saas/scripts/provisioning/apply_localization.py >> $L 2>&1
$RUN -e NC_EG_EXTRACT=/tmp/x.json -e NC_EG_POS="$POS" -e NC_EG_JOURNALS="$JRN" odoo:19 odoo shell -c /etc/odoo/odoo.server.conf -d $d --no-http --log-level=warn < /root/eg_rebuild.py >> $L 2>&1
docker start $STOP >/dev/null; rm -f /root.eg.env /root/.eg.env
for n in $(docker ps --format '{{.Names}}' | grep -i nginx); do docker exec $n nginx -s reload >/dev/null 2>&1 && echo "nginx reloaded $n"; done
date -u +"end %FT%TZ" >> $L
grep -E "^(start|end)|CLEARED|POS_|JOURNAL_|LOCALIZATION_APPLIED|REFUSED|MAPPING|REBUILT|Traceback|Error" $L | cut -c1-400
q $A < /root/eg_bal.sql > /root/egapply_${d}_before.txt; q $d < /root/eg_bal.sql > /root/egapply_${d}_after.txt
diff /root/egapply_${d}_before.txt /root/egapply_${d}_after.txt
