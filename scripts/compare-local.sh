#!/usr/bin/env bash
# Shadow mode report without Docker: waits for the production run to be published (up to 3 h).
set -uo pipefail
. "$(dirname "$0")/lib-local.sh"
LOG="data/logs/$(date +%F)-compare.log"
if [ "${RADAR_MODE:-shadow}" = "live" ]; then
  log "live mode: no shadow report" | tee -a "$LOG"; exit 0
fi
{
  ensure_system_deps || exit 1
  for _ in $(seq 1 12); do
    radar compare --recheck --push && exit 0
    code=$?; [ $code -ne 2 ] && exit $code
    log "production has not published yet: next try in 15 min"; sleep 900
  done
  exit 2
} 2>&1 | tee -a "$LOG"
exit "${PIPESTATUS[0]}"
