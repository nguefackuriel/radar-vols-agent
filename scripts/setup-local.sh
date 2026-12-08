#!/usr/bin/env bash
# Installation sans Docker (serveur Jupyter avec sudo, GPU NVIDIA) : relançable sans risque.
#   - Ollama dans ~/.local (le serveur du modèle), modèle Qwen3.8-27B en 4 bits (~18 Go)
#   - environnement Python .venv, Chromium de Playwright, Xvfb (écran virtuel)
# Usage : bash scripts/setup-local.sh
set -euo pipefail
. "$(dirname "$0")/lib-local.sh"
MODEL="${LLM_MODEL_OLLAMA:-qwen3.8:27b}"
NAME="${LLM_SERVED_NAME_OLLAMA:-radar-qwen}"

command -v nvidia-smi >/dev/null || { log "✘ pilote NVIDIA absent"; exit 1; }
sudo -n true 2>/dev/null || sudo -v

log "1/6 paquets système (Xvfb, zstd, polices)"
sudo apt-get update -qq
sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq xvfb xauth zstd fonts-noto-core fonts-noto-color-emoji >/dev/null

log "2/6 environnement Python ($(python3 --version))"
[ -d "$VENV" ] || python3 -m venv "$VENV"
"$VENV/bin/pip" install -q --upgrade pip
"$VENV/bin/pip" install -q -e ".[dev]"

log "3/6 Chromium et ses bibliothèques"
"$VENV/bin/playwright" install chromium
sudo "$VENV/bin/playwright" install-deps chromium >/dev/null

log "4/6 Ollama dans ~/.local"
if [ ! -x "$OLLAMA_BIN" ] || [ "${UPDATE_OLLAMA:-0}" = 1 ]; then
  mkdir -p "$HOME/.local"
  curl -fsSL https://ollama.com/download/ollama-linux-amd64.tar.zst | zstd -dc | tar x -C "$HOME/.local"
fi
"$OLLAMA_BIN" --version 2>/dev/null | tail -1

log "5/6 modèle $MODEL (~18 Go au premier téléchargement)"
start_ollama
"$OLLAMA_BIN" pull "$MODEL"
printf 'FROM %s\nPARAMETER num_ctx %s\n' "$MODEL" "$OLLAMA_CONTEXT_LENGTH" > data/Modelfile
"$OLLAMA_BIN" create "$NAME" -f data/Modelfile

log "6/6 fichier .env"
if [ ! -f .env ]; then cp .env.example .env; fi
set_env() { grep -q "^$1=" .env && sed -i "s|^$1=.*|$1=$2|" .env || echo "$1=$2" >> .env; }
set_env LLM_BACKEND ollama
set_env LLM_BASE_URL "http://$OLLAMA_HOST/v1"
set_env LLM_SERVED_NAME "$NAME"
set_env RADAR_DATA_DIR ./data
set_env RADAR_REPORTS_DIR ./data/reports
stop_ollama

log "✔ installation terminée. Étape suivante : bash scripts/doctor-local.sh"
