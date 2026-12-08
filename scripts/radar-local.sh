#!/usr/bin/env bash
# Run any radar command without Docker, with Ollama and the virtual screen.
# Example: bash scripts/radar-local.sh signals --site YULdeals
set -uo pipefail
. "$(dirname "$0")/lib-local.sh"
trap stop_ollama EXIT
stop_stale_ollama
ensure_system_deps || exit 1
start_ollama || exit 1
radar "$@"
