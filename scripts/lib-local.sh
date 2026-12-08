# Shared functions for the setup without Docker (Jupyter server, any NVIDIA GPU).
# Everything goes into the home folder, except a few system packages (apt) that
# ensure_system_deps installs again if the container was restarted.
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
. "$(dirname "${BASH_SOURCE[0]}")/env.sh"; load_env .env
OLLAMA_BIN="$HOME/.local/bin/ollama"
export OLLAMA_HOST="${OLLAMA_HOST:-127.0.0.1:11434}"
VENV="$ROOT/.venv"
mkdir -p data/logs

log() { printf '%s %s\n' "$(date '+%H:%M:%S')" "$*"; }

writable_dir() { mkdir -p "$1" 2>/dev/null && touch "$1/.radar-write-test" 2>/dev/null && rm -f "$1/.radar-write-test"; }

# On some lab servers ~/.ollama belongs to another account (root, shared folder): Ollama then
# cannot read its key (~/.ollama/id_ed25519) or write models. In that case Ollama gets its own
# home folder inside this repo (data/ollama-home) and the files in ~/.ollama are left untouched.
ollama_home_ok() {
  writable_dir "$HOME/.ollama" && { [ ! -e "$HOME/.ollama/id_ed25519" ] || [ -r "$HOME/.ollama/id_ed25519" ]; }
}
if [ -z "${OLLAMA_HOME_DIR:-}" ]; then
  if ollama_home_ok; then OLLAMA_HOME_DIR="$HOME"; else OLLAMA_HOME_DIR="$ROOT/data/ollama-home"; fi
fi
mkdir -p "$OLLAMA_HOME_DIR/.ollama"
if [ -z "${OLLAMA_MODELS:-}" ]; then
  OLLAMA_MODELS="$OLLAMA_HOME_DIR/.ollama/models"
  writable_dir "$OLLAMA_MODELS" || OLLAMA_MODELS="$ROOT/data/ollama-models"
fi
writable_dir "$OLLAMA_MODELS" || { log "✘ cannot write to $OLLAMA_MODELS: set OLLAMA_MODELS in .env"; }
export OLLAMA_MODELS
export OLLAMA_KEEP_ALIVE="${OLLAMA_KEEP_ALIVE:-10m}"
export OLLAMA_CONTEXT_LENGTH="${OLLAMA_CONTEXT_LENGTH:-32768}"
export CUDA_VISIBLE_DEVICES="${GPU_ID:-0}"

chromium_path() { ls -d "$HOME"/.cache/ms-playwright/chromium-*/chrome-linux*/chrome 2>/dev/null | sort | tail -1; }

system_deps_ok() {
  command -v Xvfb >/dev/null && command -v xvfb-run >/dev/null && command -v zstd >/dev/null || return 1
  local c; c="$(chromium_path)"
  [ -n "$c" ] && ! ldd "$c" 2>/dev/null | grep -q "not found"
}

ensure_system_deps() {
  system_deps_ok && return 0
  log "system packages missing (container restarted?): installing with sudo"
  sudo apt-get update -qq
  sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -qq xvfb xauth zstd fonts-noto-core fonts-noto-color-emoji >/dev/null
  [ -x "$VENV/bin/playwright" ] && sudo DEBIAN_FRONTEND=noninteractive "$VENV/bin/playwright" install-deps chromium >/dev/null 2>&1
  system_deps_ok || { log "✘ system packages still missing"; return 1; }
}

ollama_up() { curl -fsS "http://$OLLAMA_HOST/api/version" >/dev/null 2>&1; }

# An Ollama server left by an earlier run of these scripts: stop it so the new settings apply.
stop_stale_ollama() {
  if [ -f data/ollama.pid ] && kill -0 "$(cat data/ollama.pid)" 2>/dev/null; then
    kill "$(cat data/ollama.pid)" 2>/dev/null && log "old Ollama server stopped"
    sleep 2
  fi
  rm -f data/ollama.pid
}

start_ollama() {
  if ollama_up; then STARTED_OLLAMA=0; return 0; fi
  log "Ollama home: $OLLAMA_HOME_DIR/.ollama, models: $OLLAMA_MODELS"
  log "starting Ollama ($OLLAMA_HOST, GPU $CUDA_VISIBLE_DEVICES)"
  HOME="$OLLAMA_HOME_DIR" nohup "$OLLAMA_BIN" serve >>data/logs/ollama.log 2>&1 &
  echo $! > data/ollama.pid
  STARTED_OLLAMA=1
  for _ in $(seq 1 60); do ollama_up && return 0; sleep 2; done
  log "✘ Ollama does not answer (see data/logs/ollama.log)"; return 1
}

stop_ollama() {
  if [ "${STARTED_OLLAMA:-0}" = 1 ] && [ -f data/ollama.pid ]; then
    kill "$(cat data/ollama.pid)" 2>/dev/null && log "Ollama stopped (GPU freed)"
    rm -f data/ollama.pid
  fi
}

ollama_cli() { HOME="$OLLAMA_HOME_DIR" "$OLLAMA_BIN" "$@"; }

radar() { xvfb-run -a -s "-screen 0 1440x1000x24" "$VENV/bin/radar" "$@"; }
