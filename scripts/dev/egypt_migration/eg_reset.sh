#!/bin/bash
# Clean ACCOUNTING reset onto l10n_eg (no re-key). MODE=export|reh|prod.
#   export <db> <pg> <oc> <src> <etc> <vol>                      exports from the archive dump (private copy)
#   reh    <db> <pg> <oc> <src> <etc> <vol>                      rehearsal on a private copy
#   prod   <db> <pg> <oc> <src> <etc> <net> <containers to stop>  production
set -u; MODE=$1; d=$2; pg=$3; oc=$4; src=$5; etc=$6; X=$7; shift 7; STOP="$*"
A=${d}_archive_20261203; AR=/root/nc-backups/egypt-archive-20261203; RPG=ncegreh_pg; RNET=ncegreh_net
die(){ echo "ABORT: $*"; exit 1; }
docker inspect $oc --format '{{range .Config.Env}}{{println .}}{{end}}' | grep -v '^PATH=' | grep . > /root/.eg.env; chmod 600 /root/.eg.env
private(){ # $1 = target db name, $2 = source db (dump from the live/archive server)
  RPW=$(head -c 18 /dev/urandom | base64 | tr -dc A-Za-z0-9)
  docker rm -f $RPG >/dev/null 2>&1; docker network rm $RNET >/dev/null 2>&1; docker network create --internal $RNET >/dev/null
  docker run -d --name $RPG --network $RNET -e POSTGRES_USER=odoo -e POSTGRES_PASSWORD=$RPW -e POSTGRES_DB=postgres postgres:16 >/dev/null
  for _ in $(seq 1 60); do docker exec $RPG pg_isready -U odoo -d postgres >/dev/null 2>&1 && break; sleep 2; done
  docker exec $RPG createdb -U odoo $1
  docker exec -i $RPG pg_restore -U odoo -d $1 --no-owner < $AR/$d.dump >/dev/null 2>&1
  docker volume rm ncegreh_fs >/dev/null 2>&1; docker run --rm -v /var/lib/docker/volumes/$X/_data/filestore/$d:/src:ro -v ncegreh_fs:/dst alpine sh -c "mkdir -p /dst/filestore/$1 && cp -a /src/. /dst/filestore/$1/ && chown -R 100:101 /dst"
  RUN="docker run --rm -i -v $src/custom_addons:/mnt/extra-addons:ro -v $src/oca:/mnt/oca-addons:ro -v $etc/odoo.server.conf:/etc/odoo/odoo.server.conf:ro -v ncegreh_fs:/var/lib/odoo --network $RNET -e HOST=$RPG -e PORT=5432 -e USER=odoo -e PASSWORD=$RPW --env-file /root/.eg.env"
  Q(){ docker exec -i $RPG psql -U odoo -d $1 -At; }; c=$1; }
cleanup(){ docker rm -f $RPG >/dev/null 2>&1; docker network rm $RNET >/dev/null 2>&1; docker volume rm ncegreh_fs >/dev/null 2>&1; rm -f /root/.eg.env; }
shell(){ $RUN "$@" odoo:19 odoo shell -c /etc/odoo/odoo.server.conf -d $c --no-http --log-level=warn; }
case $MODE in
export)
  O=/root/nc-backups/${d}-exports-20261203; [ -e $O ] && die "$O exists"; mkdir -p $O; chmod 777 $O
  (cd $AR && sha256sum -c --quiet SHA256SUMS) || die "archive checksums"
  private egexp$d; RUN="$RUN -v $O:/out"
  shell -e NC_OUT=/out < /root/eg_export.py 2>&1 | grep -E "^EXPORT|Traceback|Error" ; cleanup
  chmod 755 $O; cd $O && sha256sum * > SHA256SUMS && chmod -R a-w $O; ls -la $O | tail -40 ;;
reh|prod)
  if [ $MODE = reh ]; then private egreh$d; KEEPB=$(Q $c < /root/eg_keep.sql)
  else
    c=$d; RUN="docker run --rm -i --volumes-from $oc --network $X --env-file /root/.eg.env"; Q(){ docker exec -i $pg psql -U odoo -d $1 -At; }
    [ "$(Q $d < /root/eg_bal.sql | md5sum)" = "$(Q $A < /root/eg_bal.sql | md5sum)" ] || die "live books differ from the archive"
    [ "$(Q $d <<< 'select count(*)||max(write_date)::text from account_move')" = "$(Q $A <<< 'select count(*)||max(write_date)::text from account_move')" ] || die "moves changed since the archive"
    KEEPB=$(Q $c < /root/eg_keep.sql); docker stop -t 60 $STOP >/dev/null || die stop
  fi
  Q $c <<< "select key||'='||value from ir_config_parameter order by 1" > /root/egp_before.txt; L=/root/egreset_${MODE}_$d.log; date -u +"start %FT%TZ" > $L
  JRN=$(Q $c <<< "select coalesce(json_agg(json_build_object('code',code,'type',type,'name',name->>'en_US') order by id),'[]') from account_journal where type in ('bank','cash')")
  shell -e NC_EG_CLEAR_CONFIRM=$c < /root/eg_clear.py >> $L 2>&1
  CAP=$(shell -e NC_EG_CLEAR_CONFIRM=$c < /root/eg_capture.py 2>>$L | grep '^CAPTURE=' | sed 's/^CAPTURE=//'); echo "CAPTURE=$CAP" >> $L
  ok=1; grep -q "left_moves=0 left_payments=0" $L && [ -n "$CAP" ] || ok=0
  [ $ok = 1 ] && { $RUN odoo:19 odoo -c /etc/odoo/odoo.server.conf -d $c --db-filter="^$c\$" -i l10n_eg --stop-after-init --no-http --workers=0 --max-cron-threads=0 >> $L 2>&1 || ok=0; }
  [ $ok = 1 ] && { shell -e NC_LOC_CHART=eg -e NC_LOC_CURRENCY=EGP -e NC_LOC_COUNTRY=EG < $src/custom_addons/ncollection_saas/scripts/provisioning/apply_localization.py >> $L 2>&1; grep -q LOCALIZATION_APPLIED=eg/EGP $L || ok=0; }
  [ $ok = 1 ] && shell -e NC_EG_JOURNALS="$JRN" -e NC_EG_CAPTURE="$CAP" < /root/eg_restore_config.py >> $L 2>&1
  [ $MODE = prod ] && { docker start $STOP >/dev/null; systemctl reload nginx 2>/dev/null; }
  date -u +"end %FT%TZ" >> $L
  grep -E "^(start|end)|CLEARED|CAPTURE=|LOCALIZATION_APPLIED|REFUSED|JOURNAL_|CHARGE_TYPE|TAX_MAP|WORKFLOW|AFTER_ROLLBACK|Traceback|Error" $L | cut -c1-500
  echo "STATE $(Q $c < /root/eg_state.sql)"
  Q $c <<< "select key||'='||value from ir_config_parameter order by 1" > /root/egp_after.txt; diff /root/egp_before.txt /root/egp_after.txt | cut -c1-160 | sed 's/^/PARAM /'
  KEEPA=$(Q $c < /root/eg_keep.sql); echo "$KEEPB" | grep -q "^users=" && [ "$KEEPB" = "$KEEPA" ] && echo "NON_ACCOUNTING_DATA_IDENTICAL" || { echo "NON_ACCOUNTING_DIFF"; echo "before $KEEPB"; echo "after  $KEEPA"; }
  [ $MODE = reh ] && cleanup; rm -f /root/.eg.env
  [ $ok = 1 ] || echo "ABORT: a step failed — restore from $AR/$d.dump if this was production" ;;
esac
