#!/usr/bin/env bash
# Setup without Docker (Jupyter server with sudo, NVIDIA GPU). Safe to run again.
#   - Ollama in ~/.local (the model server), Qwen3.8-27B model in 4 bits (~18 GB)
#   - Python environment .venv, Playwright Chromium, Xvfb (virtual screen)
# Usage: bash scripts/setup-local.sh
set -euo pipefail
. "$(dirname "$0")/lib-local.sh"
MODEL="${LLM_MODEL_OLLAMA:-qwen3.8:27b}"
NAME="${LLM_SERVED_NAME_OLLAMA:-radar-qwen}"

command -v nvidia-smi >/dev/null || { log "✘ NVIDIA driver missing"; exit 1; }

# Downloads can be cut by the network: retry instead of stopping.
retry() {
  local n
  for n in 1 2 3 4 5; do
    "$@" && return 0
    log "attempt $n failed, trying again in $((n * 10)) s: $*"
    sleep $((n * 10))
  done
  log "✘ still failing after 5 attempts: $*"; return 1
}
PIP_OPTS=(--retries 10 --timeout 60 --progress-bar off)

# The same pip error at every try usually means a broken file in the pip cache:
# after a first failure, pip runs without its cache; if it still fails, print details.
pip_install() {
  local n
  "$VENV/bin/pip" install -q "${PIP_OPTS[@]}" "$@" && return 0
  for n in 1 2 3; do
    log "pip failed: trying again without the pip cache (attempt $n)"
    "$VENV/bin/pip" install -q --no-cache-dir "${PIP_OPTS[@]}" "$@" && return 0
    sleep $((n * 10))
  done
  log "✘ pip still failing. Details to share:"
  local hide='s#//[^/@ ]*@#//***@#g'       # never print a password found in a URL
  "$VENV/bin/pip" config list 2>/dev/null | sed "$hide; s/^/    pip config: /"
  env | grep -iE '^(pip_|https?_proxy|no_proxy)' | sed "$hide; s/^/    env: /"
  "$VENV/bin/pip" install --no-cache-dir "${PIP_OPTS[@]}" -v "$@" 2>&1 \
    | grep -E "Looking in|Collecting|Downloading|Obtaining|ERROR|Error" | tail -20 | sed "$hide; s/^/    /"
  return 1
}
sudo -n true 2>/dev/null || sudo -v
stop_stale_ollama
trap stop_ollama EXIT          # never leave a server running if the setup stops

log "1/6 system packages (Xvfb, zstd, fonts)"
retry sudo apt-get update -qq
retry sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq xvfb xauth zstd fonts-noto-core fonts-noto-color-emoji >/dev/null

PY="${PYTHON:-python3}"
"$PY" -c 'import sys; sys.exit(sys.version_info < (3, 11))' \
  || { log "✘ Python 3.11 or newer needed ($("$PY" --version 2>&1)): PYTHON=/path/to/python3.11 bash $0"; exit 1; }
log "2/6 Python environment ($("$PY" --version), $(command -v "$PY"))"
[ -d "$VENV" ] || "$PY" -m venv "$VENV"
export PYTHONWARNINGS=ignore
pip_install --upgrade pip
pip_install -e ".[dev]"

log "3/6 Chromium and its libraries"
retry "$VENV/bin/playwright" install chromium
retry sudo DEBIAN_FRONTEND=noninteractive "$VENV/bin/playwright" install-deps chromium >/dev/null 2>&1

log "4/6 Ollama in ~/.local"
if [ ! -x "$OLLAMA_BIN" ] || [ "${UPDATE_OLLAMA:-0}" = 1 ]; then
  mkdir -p "$HOME/.local" data/downloads
  # saved to a file first, so a cut download resumes where it stopped (-C -)
  ARCHIVE=data/downloads/ollama-linux-amd64.tar.zst
  if ! { [ -f "$ARCHIVE" ] && zstd -tq "$ARCHIVE" 2>/dev/null; }; then
    retry curl -fsSL --retry 5 --retry-all-errors -C - -o "$ARCHIVE" \
      https://ollama.com/download/ollama-linux-amd64.tar.zst
  fi
  zstd -dc "$ARCHIVE" | tar x -C "$HOME/.local"
  rm -f "$ARCHIVE"
fi
ollama_cli --version 2>&1 | grep -o 'version is .*' | tail -1

log "5/6 model $MODEL (~18 GB on first download)"
start_ollama
retry ollama_cli pull "$MODEL"          # a cut download resumes where it stopped
printf 'FROM %s\nPARAMETER num_ctx %s\n' "$MODEL" "$OLLAMA_CONTEXT_LENGTH" > data/Modelfile
ollama_cli create "$NAME" -f data/Modelfile

log "6/6 .env file"
if [ ! -f .env ]; then cp .env.example .env; fi
set_env() { grep -q "^$1=" .env && sed -i "s|^$1=.*|$1=$2|" .env || echo "$1=$2" >> .env; }
set_env LLM_BACKEND ollama
set_env LLM_BASE_URL "http://$OLLAMA_HOST/v1"
set_env LLM_SERVED_NAME "$NAME"
set_env RADAR_DATA_DIR ./data
set_env RADAR_REPORTS_DIR ./data/reports
set_env OLLAMA_HOME_DIR "$OLLAMA_HOME_DIR"
set_env OLLAMA_MODELS "$OLLAMA_MODELS"
stop_ollama

log "✔ setup done. Next step: bash scripts/doctor-local.sh"
