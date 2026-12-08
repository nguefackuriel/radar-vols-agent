#!/usr/bin/env bash
# Exécution de l'agent sans Docker. Usage : scripts/run-local.sh [shadow|live] [options de radar run]
set -uo pipefail
. "$(dirname "$0")/lib-local.sh"
MODE="${1:-${RADAR_MODE:-shadow}}"; shift || true
LOG="data/logs/$(date +%F)-run.log"
{
  log "=== démarrage ($MODE)"
  ensure_system_deps && start_ollama && radar run --mode "$MODE" "$@"
  code=$?
  [ "${STOP_LLM_AFTER_RUN:-1}" = 1 ] && stop_ollama
  log "=== fin (code $code)"
  exit $code
} 2>&1 | tee -a "$LOG"
exit "${PIPESTATUS[0]}"
