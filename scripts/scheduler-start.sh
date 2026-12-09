#!/usr/bin/env bash
# Start the scheduler in its own session, so closing or reloading the Jupyter terminal does not stop it.
#   bash scripts/scheduler-start.sh          start (does nothing if it already runs)
#   bash scripts/scheduler-start.sh status   is it running, and the next job
set -uo pipefail
cd "$(dirname "$0")/.."
mkdir -p data/logs
running() {   # alive and not a zombie
  [ -f data/scheduler.pid ] && kill -0 "$(cat data/scheduler.pid)" 2>/dev/null &&
    [ "$(ps -o stat= -p "$(cat data/scheduler.pid)" 2>/dev/null | cut -c1)" != "Z" ]
}
if [ "${1:-}" = "status" ]; then
  if running; then echo "Scheduler running (pid $(cat data/scheduler.pid))."; else echo "Scheduler NOT running."; fi
  tail -3 data/logs/scheduler.log 2>/dev/null
  exit 0
fi
if running; then echo "Scheduler already running (pid $(cat data/scheduler.pid))."; tail -1 data/logs/scheduler.log; exit 0; fi
setsid nohup bash scripts/scheduler.sh >/dev/null 2>&1 </dev/null &
sleep 2
if running; then echo "Scheduler started (pid $(cat data/scheduler.pid))."; tail -1 data/logs/scheduler.log
else echo "Scheduler did not start, see data/logs/scheduler.log"; exit 1; fi
