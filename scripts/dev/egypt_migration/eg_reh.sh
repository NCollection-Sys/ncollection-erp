#!/bin/bash
# Private rehearsal of the Egyptian accounting rebuild. Usage: eg_reh.sh <db> <dbcontainer> <odoocontainer> <srcdir> <etcdir> <volume>
set -u; d=$1; pg=$2; oc=$3; src=$4; etc=$5; vol=$6; c=egreh$d; RPG=ncegreh_pg; RNET=ncegreh_net
RPW=$(head -c 18 /dev/urandom | base64 | tr -dc A-Za-z0-9)
docker rm -f $RPG >/dev/null 2>&1; docker network rm $RNET >/dev/null 2>&1; docker network create --internal $RNET >/dev/null
docker run -d --name $RPG --network $RNET -e POSTGRES_USER=odoo -e POSTGRES_PASSWORD=$RPW -e POSTGRES_DB=postgres postgres:16 >/dev/null
for _ in $(seq 1 60); do docker exec $RPG pg_isready -U odoo -d postgres >/dev/null 2>&1 && break; sleep 2; done
docker exec $RPG createdb -U odoo $c
docker exec $pg pg_dump -U odoo -Fc -d $d | docker exec -i $RPG pg_restore -U odoo -d $c --no-owner >/dev/null 2>&1
docker volume rm ncegreh_fs >/dev/null 2>&1; docker run --rm -v /var/lib/docker/volumes/$vol/_data/filestore/$d:/src:ro -v ncegreh_fs:/dst alpine sh -c "mkdir -p /dst/filestore/$c && cp -a /src/. /dst/filestore/$c/ && chown -R 100:101 /dst"
docker inspect $oc --format '{{range .Config.Env}}{{println .}}{{end}}' | grep -v '^PATH=' | grep . > /root/.eg.env; chmod 600 /root/.eg.env
RUN="docker run --rm -i -v $src/custom_addons:/mnt/extra-addons:ro -v $src/oca:/mnt/oca-addons:ro -v $etc/odoo.server.conf:/etc/odoo/odoo.server.conf:ro -v ncegreh_fs:/var/lib/odoo -v /root/${d}_extract.json:/tmp/x.json:ro --network $RNET -e HOST=$RPG -e PORT=5432 -e USER=odoo -e PASSWORD=$RPW --env-file /root/.eg.env"
bal(){ docker exec -i $RPG psql -U odoo -d $c -At < /root/eg_bal.sql; }
POS=$(docker exec $RPG psql -U odoo -d $c -Atc "select coalesce(json_agg(name),'[]') from pos_config" 2>/dev/null || echo "[]"); echo "POS=$POS"
JRN=$(docker exec $RPG psql -U odoo -d $c -Atc "select coalesce(json_agg(json_build_object('code',code,'type',type,'name',name->>'en_US')),'[]') from account_journal where type in ('bank','cash')"); echo "JRN=$JRN"
bal > /root/egreh_${d}_before.txt
$RUN -e NC_EG_CLEAR_CONFIRM=$c odoo:19 odoo shell -c /etc/odoo/odoo.server.conf -d $c --no-http --log-level=warn < /root/eg_clear.py > /root/egreh_${d}.log 2>&1
$RUN odoo:19 odoo -c /etc/odoo/odoo.server.conf -d $c --db-filter="^$c\$" -i l10n_eg --stop-after-init --no-http --workers=0 --max-cron-threads=0 >> /root/egreh_${d}.log 2>&1; echo "install rc=$?"
$RUN -e NC_LOC_CHART=eg -e NC_LOC_CURRENCY=EGP -e NC_LOC_COUNTRY=EG odoo:19 odoo shell -c /etc/odoo/odoo.server.conf -d $c --no-http --log-level=warn < $src/custom_addons/ncollection_saas/scripts/provisioning/apply_localization.py >> /root/egreh_${d}.log 2>&1
$RUN -e NC_EG_EXTRACT=/tmp/x.json -e NC_EG_POS="$POS" -e NC_EG_JOURNALS="$JRN" odoo:19 odoo shell -c /etc/odoo/odoo.server.conf -d $c --no-http --log-level=warn < /root/eg_rebuild.py >> /root/egreh_${d}.log 2>&1
bal > /root/egreh_${d}_after.txt
grep -E "CLEARED|POS_|JOURNAL_|LOCALIZATION_APPLIED|REFUSED|MAPPING|REBUILT|Error|Traceback" /root/egreh_${d}.log | cut -c1-600
docker exec $RPG psql -U odoo -d $c -Atc "select code_store->>'1', name->>'en_US', account_type from account_account where id in (select distinct account_id from account_move_line) order by 1"
diff /root/egreh_${d}_before.txt /root/egreh_${d}_after.txt && echo BALANCES_IDENTICAL
rm -f /root/.eg.env
