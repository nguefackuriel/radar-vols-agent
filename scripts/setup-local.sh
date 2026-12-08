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
sudo -n true 2>/dev/null || sudo -v

log "1/6 system packages (Xvfb, zstd, fonts)"
sudo apt-get update -qq
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq xvfb xauth zstd fonts-noto-core fonts-noto-color-emoji >/dev/null

PY="${PYTHON:-python3}"
"$PY" -c 'import sys; sys.exit(sys.version_info < (3, 11))' \
  || { log "✘ Python 3.11 or newer needed ($("$PY" --version 2>&1)): PYTHON=/path/to/python3.11 bash $0"; exit 1; }
log "2/6 Python environment ($("$PY" --version), $(command -v "$PY"))"
[ -d "$VENV" ] || "$PY" -m venv "$VENV"
export PYTHONWARNINGS=ignore
"$VENV/bin/pip" install -q --upgrade pip
"$VENV/bin/pip" install -q -e ".[dev]"

log "3/6 Chromium and its libraries"
"$VENV/bin/playwright" install chromium
sudo "$VENV/bin/playwright" install-deps chromium >/dev/null

log "4/6 Ollama in ~/.local"
if [ ! -x "$OLLAMA_BIN" ] || [ "${UPDATE_OLLAMA:-0}" = 1 ]; then
  mkdir -p "$HOME/.local"
  curl -fsSL https://ollama.com/download/ollama-linux-amd64.tar.zst | zstd -dc | tar x -C "$HOME/.local"
fi
"$OLLAMA_BIN" --version 2>/dev/null | tail -1

log "5/6 model $MODEL (~18 GB on first download)"
start_ollama
"$OLLAMA_BIN" pull "$MODEL"
printf 'FROM %s\nPARAMETER num_ctx %s\n' "$MODEL" "$OLLAMA_CONTEXT_LENGTH" > data/Modelfile
"$OLLAMA_BIN" create "$NAME" -f data/Modelfile

log "6/6 .env file"
if [ ! -f .env ]; then cp .env.example .env; fi
set_env() { grep -q "^$1=" .env && sed -i "s|^$1=.*|$1=$2|" .env || echo "$1=$2" >> .env; }
set_env LLM_BACKEND ollama
set_env LLM_BASE_URL "http://$OLLAMA_HOST/v1"
set_env LLM_SERVED_NAME "$NAME"
set_env RADAR_DATA_DIR ./data
set_env RADAR_REPORTS_DIR ./data/reports
stop_ollama

log "✔ setup done. Next step: bash scripts/doctor-local.sh"
