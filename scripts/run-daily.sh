#!/usr/bin/env bash
# Exécution quotidienne : démarre vLLM, lance l'agent (le modèle charge pendant le balayage
# d'Explorer), puis libère le GPU. Usage : scripts/run-daily.sh [shadow|live]
set -uo pipefail
cd "$(dirname "$0")/.."
set -a; [ -f .env ] && . ./.env; set +a
MODE="${1:-${RADAR_MODE:-shadow}}"
mkdir -p data/logs
LOG="data/logs/$(date +%F)-run.log"
exec >>"$LOG" 2>&1
echo "=== $(date -Is) démarrage ($MODE)"

docker compose up -d vllm
docker compose run --rm -e RADAR_MODE="$MODE" agent run --mode "$MODE"
status=$?

if [ "${STOP_VLLM_AFTER_RUN:-1}" = "1" ]; then
  docker compose stop vllm
fi
echo "=== $(date -Is) fin (code $status)"
exit $status
