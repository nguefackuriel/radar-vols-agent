#!/usr/bin/env bash
# Rapport du mode ombre : attend que l'agent en production ait publié son exécution du jour,
# compare, revérifie les écarts et publie le rapport dans reports/ du dépôt.
set -uo pipefail
cd "$(dirname "$0")/.."
set -a; [ -f .env ] && . ./.env; set +a
mkdir -p data/logs
LOG="data/logs/$(date +%F)-compare.log"
exec >>"$LOG" 2>&1
echo "=== $(date -Is) comparaison"
for i in $(seq 1 12); do                      # jusqu'à 3 h d'attente (toutes les 15 min)
  docker compose run --rm agent compare --recheck --push && exit 0
  code=$?
  [ $code -ne 2 ] && exit $code                # 2 = la production n'a pas encore publié
  sleep 900
done
echo "La production n'a rien publié aujourd'hui."
exit 2
