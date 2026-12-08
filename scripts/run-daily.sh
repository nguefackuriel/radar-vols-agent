#!/usr/bin/env bash
# Daily run with Docker: start vLLM, run the agent (the model loads while Explorer is
# scanned), then free the GPU. Usage: scripts/run-daily.sh [shadow|live]
set -uo pipefail
cd "$(dirname "$0")/.."
. scripts/env.sh; load_env .env
MODE="${1:-${RADAR_MODE:-shadow}}"
mkdir -p data/logs
LOG="data/logs/$(date +%F)-run.log"
exec >>"$LOG" 2>&1
echo "=== $(date -Is) start ($MODE)"

docker compose up -d vllm
docker compose run --rm -e RADAR_MODE="$MODE" agent run --mode "$MODE"
status=$?

if [ "${STOP_LLM_AFTER_RUN:-1}" = "1" ]; then
  docker compose stop vllm
fi
echo "=== $(date -Is) end (code $status)"
exit $status
