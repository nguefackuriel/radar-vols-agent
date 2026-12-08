#!/usr/bin/env bash
# Rapport du mode ombre sans Docker : attend la publication de la production (jusqu'à 3 h).
set -uo pipefail
. "$(dirname "$0")/lib-local.sh"
LOG="data/logs/$(date +%F)-compare.log"
{
  ensure_system_deps || exit 1
  for _ in $(seq 1 12); do
    radar compare --recheck --push && exit 0
    code=$?; [ $code -ne 2 ] && exit $code
    log "la production n'a pas encore publié : nouvel essai dans 15 min"; sleep 900
  done
  exit 2
} 2>&1 | tee -a "$LOG"
exit "${PIPESTATUS[0]}"
