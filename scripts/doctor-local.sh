#!/usr/bin/env bash
# Diagnostic complet de la version sans Docker (modèle, Google, sites, accès).
set -uo pipefail
. "$(dirname "$0")/lib-local.sh"
ensure_system_deps || exit 1
start_ollama || exit 1
radar doctor --wait 120 "$@"; code=$?
stop_ollama
exit $code
