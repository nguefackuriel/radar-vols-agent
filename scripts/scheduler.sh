#!/usr/bin/env bash
# Planificateur sans cron ni systemd (conteneur Jupyter) : lance l'agent à 8 h 23 et le rapport
# à 10 h 45, heure de Montréal, tant que le conteneur tourne.
#   démarrer : nohup bash scripts/scheduler.sh >/dev/null 2>&1 &
#   état     : tail data/logs/scheduler.log
#   arrêter  : kill "$(cat data/scheduler.pid)"
set -uo pipefail
. "$(dirname "$0")/lib-local.sh"
RUN_AT="${RUN_AT:-08:23}"; COMPARE_AT="${COMPARE_AT:-10:45}"
if [ -f data/scheduler.pid ] && kill -0 "$(cat data/scheduler.pid)" 2>/dev/null; then
  echo "Planificateur déjà lancé (pid $(cat data/scheduler.pid))."; exit 0
fi
echo $$ > data/scheduler.pid
exec >>data/logs/scheduler.log 2>&1
next() {  # prochaine occurrence de HH:MM à Montréal, en secondes depuis 1970
  local t; t=$(TZ=America/Toronto date -d "today $1" +%s)
  [ "$t" -le "$(date +%s)" ] && t=$(TZ=America/Toronto date -d "tomorrow $1" +%s)
  echo "$t"
}
log "planificateur démarré : agent à $RUN_AT, rapport à $COMPARE_AT (heure de Montréal)"
while true; do
  r=$(next "$RUN_AT"); c=$(next "$COMPARE_AT")
  if [ "$r" -le "$c" ]; then job="$ROOT/scripts/run-local.sh"; at=$r; else job="$ROOT/scripts/compare-local.sh"; at=$c; fi
  log "prochaine tâche : $(basename "$job") à $(TZ=America/Toronto date -d "@$at" '+%F %H:%M')"
  sleep $(( at - $(date +%s) ))
  bash "$job" >/dev/null 2>&1
  log "$(basename "$job") terminé (code $?)"
done
