#!/usr/bin/env bash
# Full check of the setup without Docker (model, Google, deal sites, access keys).
set -uo pipefail
. "$(dirname "$0")/lib-local.sh"
trap stop_ollama EXIT
stop_stale_ollama
ensure_system_deps || exit 1
start_ollama || exit 1
radar doctor --wait 120 "$@"; code=$?
stop_ollama
exit $code
