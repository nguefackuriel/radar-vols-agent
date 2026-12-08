# Fonctions communes de la version sans Docker (serveur Jupyter, GPU NVIDIA quelconque).
# Tout est installé dans le dossier personnel, sauf quelques paquets système (apt) que
# ensure_system_deps réinstalle si le conteneur a été redémarré.
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
set -a; [ -f .env ] && . ./.env; set +a
OLLAMA_BIN="$HOME/.local/bin/ollama"
export OLLAMA_HOST="${OLLAMA_HOST:-127.0.0.1:11434}"
export OLLAMA_MODELS="${OLLAMA_MODELS:-$HOME/.ollama/models}"
export OLLAMA_KEEP_ALIVE="${OLLAMA_KEEP_ALIVE:-10m}"
export OLLAMA_CONTEXT_LENGTH="${OLLAMA_CONTEXT_LENGTH:-32768}"
export CUDA_VISIBLE_DEVICES="${GPU_ID:-0}"
VENV="$ROOT/.venv"
mkdir -p data/logs

log() { printf '%s %s\n' "$(date '+%H:%M:%S')" "$*"; }

chromium_path() { ls -d "$HOME"/.cache/ms-playwright/chromium-*/chrome-linux*/chrome 2>/dev/null | sort | tail -1; }

system_deps_ok() {
  command -v Xvfb >/dev/null && command -v xvfb-run >/dev/null && command -v zstd >/dev/null || return 1
  local c; c="$(chromium_path)"
  [ -n "$c" ] && ! ldd "$c" 2>/dev/null | grep -q "not found"
}

ensure_system_deps() {
  system_deps_ok && return 0
  log "paquets système manquants (conteneur redémarré ?) : installation avec sudo"
  sudo apt-get update -qq
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq xvfb xauth zstd fonts-noto-core fonts-noto-color-emoji >/dev/null
  [ -x "$VENV/bin/playwright" ] && sudo "$VENV/bin/playwright" install-deps chromium >/dev/null
  system_deps_ok || { log "✘ dépendances système incomplètes"; return 1; }
}

ollama_up() { curl -fsS "http://$OLLAMA_HOST/api/version" >/dev/null 2>&1; }

start_ollama() {
  if ollama_up; then STARTED_OLLAMA=0; return 0; fi
  log "démarrage d'Ollama ($OLLAMA_HOST, GPU $CUDA_VISIBLE_DEVICES)"
  nohup "$OLLAMA_BIN" serve >>data/logs/ollama.log 2>&1 &
  echo $! > data/ollama.pid
  STARTED_OLLAMA=1
  for _ in $(seq 1 60); do ollama_up && return 0; sleep 2; done
  log "✘ Ollama ne répond pas (voir data/logs/ollama.log)"; return 1
}

stop_ollama() {
  if [ "${STARTED_OLLAMA:-0}" = 1 ] && [ -f data/ollama.pid ]; then
    kill "$(cat data/ollama.pid)" 2>/dev/null && log "Ollama arrêté (GPU libéré)"
    rm -f data/ollama.pid
  fi
}

radar() { xvfb-run -a -s "-screen 0 1440x1000x24" "$VENV/bin/radar" "$@"; }
