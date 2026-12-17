#!/usr/bin/env bash
# Scheduler with no cron and no systemd (Jupyter container): runs the agent at 8:23 and the
# report at 10:45, Montreal time, as long as the container is up.
#   start:  bash scripts/scheduler-start.sh      (detached from the terminal)
#   status: bash scripts/scheduler-start.sh status
#   stop:   kill "$(cat data/scheduler.pid)"
set -uo pipefail
. "$(dirname "$0")/lib-local.sh"
RUN_AT="${RUN_AT:-08:23}"; COMPARE_AT="${COMPARE_AT:-10:45}"
if [ -f data/scheduler.pid ] && kill -0 "$(cat data/scheduler.pid)" 2>/dev/null; then
  echo "Scheduler already running (pid $(cat data/scheduler.pid))."; exit 0
fi
echo $$ > data/scheduler.pid
exec >>data/logs/scheduler.log 2>&1 </dev/null
trap 'log "got signal HUP, still running"' HUP
trap 'log "scheduler stopped by signal TERM"; exit 143' TERM
trap 'log "scheduler stopped by signal INT"; exit 130' INT
trap 'c=$?; kill $(jobs -p) 2>/dev/null; rm -f data/scheduler.pid; log "scheduler exited (code $c)"' EXIT
next() {  # next HH:MM in Montreal, in seconds since 1970
  local t; t=$(TZ=America/Toronto date -d "today $1" +%s)
  [ "$t" -le "$(date +%s)" ] && t=$(TZ=America/Toronto date -d "tomorrow $1" +%s)
  echo "$t"
}
log "scheduler started: agent at $RUN_AT, report at $COMPARE_AT (Montreal time)"
while true; do
  r=$(next "$RUN_AT"); c=$(next "$COMPARE_AT")
  if [ "$r" -le "$c" ]; then job="$ROOT/scripts/run-local.sh"; at=$r; else job="$ROOT/scripts/compare-local.sh"; at=$c; fi
  log "next job: $(basename "$job") at $(TZ=America/Toronto date -d "@$at" '+%F %H:%M')"
  sleep $(( at - $(date +%s) )) & wait $!     # wait: lets a kill stop the scheduler at once
  ( forget_env .env; bash "$job" ) >/dev/null 2>&1
  log "$(basename "$job") done (code $?)"
done
