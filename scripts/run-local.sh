#!/usr/bin/env bash
# Run the agent without Docker. Usage: scripts/run-local.sh [shadow|live] [radar run options]
set -uo pipefail
. "$(dirname "$0")/lib-local.sh"
MODE="${1:-${RADAR_MODE:-shadow}}"; shift || true
LOG="data/logs/$(date +%F)-run.log"
{
  log "=== start ($MODE)"
  ensure_system_deps && start_ollama && radar run --mode "$MODE" "$@"
  code=$?
  [ "${STOP_LLM_AFTER_RUN:-1}" = 1 ] && stop_ollama
  log "=== end (code $code)"
  exit $code
} 2>&1 | tee -a "$LOG"
exit "${PIPESTATUS[0]}"
