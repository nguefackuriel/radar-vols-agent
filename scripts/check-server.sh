#!/usr/bin/env bash
# Server check (read only, no admin rights needed).
# Usage: bash scripts/check-server.sh   then copy the whole output.
ok()  { printf '  ✔ %s\n' "$*"; }
no()  { printf '  ✘ %s\n' "$*"; }
inf() { printf '  · %s\n' "$*"; }

echo "== System"
if [ -r /etc/os-release ]; then . /etc/os-release; inf "$PRETTY_NAME (id=$ID, version=${VERSION_ID:-?})"; fi
inf "kernel $(uname -r), architecture $(uname -m)"
inf "user $USER, groups: $(id -nG)"
if [ -f /.dockerenv ] || [ -f /run/.containerenv ] || ! grep -qxE 'systemd|init' /proc/1/comm 2>/dev/null; then
  inf "running inside a container (process 1: $(cat /proc/1/comm 2>/dev/null), up for $(ps -o etime= -p 1 | xargs))"
fi

echo "== Admin rights"
if sudo -n true 2>/dev/null; then ok "sudo without password"
elif id -nG | grep -qwE 'sudo|wheel|admin'; then ok "member of sudo/wheel (sudo with password)"
else no "no sudo (ask the lab admin, or use the setup without Docker)"; fi

echo "== GPU"
if command -v nvidia-smi >/dev/null; then
  nvidia-smi --query-gpu=index,name,memory.total,memory.used,driver_version,compute_cap --format=csv,noheader | sed 's/^/  · GPU /'
  inf "CUDA (driver): $(nvidia-smi | grep -o 'CUDA Version: [0-9.]*' | head -1)"
  procs=$(nvidia-smi --query-compute-apps=pid,used_memory --format=csv,noheader 2>/dev/null | wc -l)
  inf "processes using the GPU now: $procs"
else no "nvidia-smi not found: NVIDIA driver missing (the admin installs it)"; fi

echo "== Containers"
for c in docker podman apptainer singularity; do
  if command -v $c >/dev/null; then ok "$c: $($c --version 2>/dev/null | head -1)"; else inf "$c: missing"; fi
done
if command -v dpkg >/dev/null; then
  conflicts=$(dpkg -l docker.io docker-compose docker-compose-v2 podman-docker containerd runc 2>/dev/null | awk '/^ii/{print $2}' | xargs)
  [ -n "$conflicts" ] && no "packages that conflict with Docker: $conflicts" || ok "no conflicting package"
fi

echo "== Tools"
for t in python3 git curl; do
  if command -v $t >/dev/null; then ok "$t: $($t --version 2>&1 | head -1 | cut -c1-60)"; else inf "$t: missing"; fi
done
command -v Xvfb >/dev/null && ok "Xvfb: present" || inf "Xvfb: missing (setup-local.sh installs it)"

for d in "$HOME/.config" "$HOME/.cache" "$HOME/.ollama"; do
  if [ ! -e "$d" ]; then inf "$d: missing (will be created)"
  elif [ -w "$d" ]; then ok "$d: writable"
  else no "$d: not writable (owner: $(stat -c %U "$d")); the scripts use folders inside data/ instead"; fi
done

echo "== Resources"
inf "memory: $(free -g 2>/dev/null | awk '/Mem:/{print $2" GB total, "$7" GB available"}')"
for d in "$HOME" /var/lib /; do inf "disk $d: $(df -h "$d" 2>/dev/null | awk 'NR==2{print $4" free of "$2}')"; done

echo "== Network (HTTP codes)"
for u in https://www.google.com/travel/flights https://huggingface.co https://ollama.com https://download.docker.com \
         https://registry-1.docker.io/v2/ https://nvidia.github.io https://github.com https://www.yuldeals.com; do
  code=$(curl -s -o /dev/null -m 15 -w '%{http_code}' "$u" 2>/dev/null)
  case "$code" in 2*|3*|401) ok "$u -> $code" ;; *) no "$u -> ${code:-no answer}" ;; esac
done
[ -n "${http_proxy:-}${https_proxy:-}${HTTPS_PROXY:-}" ] && inf "proxy set: ${https_proxy:-${HTTPS_PROXY:-$http_proxy}}"
echo "== End of check"
