#!/usr/bin/env bash
# Shadow mode report with Docker: wait until the production agent has published today's run,
# compare, check the differences again and publish the report to reports/ in this repository.
set -uo pipefail
cd "$(dirname "$0")/.."
. scripts/env.sh; load_env .env
mkdir -p data/logs
LOG="data/logs/$(date +%F)-compare.log"
exec >>"$LOG" 2>&1
echo "=== $(date -Is) compare"
for i in $(seq 1 12); do                      # wait up to 3 h (every 15 min)
  docker compose run --rm agent compare --recheck --push && exit 0
  code=$?
  [ $code -ne 2 ] && exit $code                # 2 = production has not published yet
  sleep 900
done
echo "Production published nothing today."
exit 2
