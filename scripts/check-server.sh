#!/usr/bin/env bash
# Diagnostic du serveur (lecture seule, aucun droit administrateur requis).
# Usage : bash scripts/check-server.sh   puis copier toute la sortie.
ok()  { printf '  ✔ %s\n' "$*"; }
no()  { printf '  ✘ %s\n' "$*"; }
inf() { printf '  · %s\n' "$*"; }

echo "== Système"
if [ -r /etc/os-release ]; then . /etc/os-release; inf "$PRETTY_NAME (id=$ID, version=${VERSION_ID:-?})"; fi
inf "noyau $(uname -r), architecture $(uname -m)"
inf "utilisateur $USER, groupes : $(id -nG)"

echo "== Droits administrateur"
if sudo -n true 2>/dev/null; then ok "sudo sans mot de passe"
elif id -nG | grep -qwE 'sudo|wheel|admin'; then ok "membre du groupe sudo/wheel (sudo avec mot de passe)"
else no "pas de sudo apparent (installer Docker demandera l'admin du labo, ou on passe à la version sans Docker)"; fi

echo "== GPU"
if command -v nvidia-smi >/dev/null; then
  nvidia-smi --query-gpu=index,name,memory.total,memory.used,driver_version --format=csv,noheader | sed 's/^/  · GPU /'
  inf "CUDA (pilote) : $(nvidia-smi | grep -o 'CUDA Version: [0-9.]*' | head -1)"
  procs=$(nvidia-smi --query-compute-apps=pid,used_memory --format=csv,noheader 2>/dev/null | wc -l)
  inf "processus qui utilisent le GPU en ce moment : $procs"
else no "nvidia-smi introuvable : pilote NVIDIA absent (installation par l'admin)"; fi

echo "== Conteneurs"
for c in docker podman apptainer singularity; do
  if command -v $c >/dev/null; then ok "$c : $($c --version 2>/dev/null | head -1)"; else inf "$c : absent"; fi
done
if command -v dpkg >/dev/null; then
  conflicts=$(dpkg -l docker.io docker-compose docker-compose-v2 podman-docker containerd runc 2>/dev/null | awk '/^ii/{print $2}' | xargs)
  [ -n "$conflicts" ] && no "paquets qui entrent en conflit avec Docker : $conflicts" || ok "aucun paquet en conflit"
fi

echo "== Outils"
for t in python3 git curl; do
  if command -v $t >/dev/null; then ok "$t : $($t --version 2>&1 | head -1 | cut -c1-60)"; else inf "$t : absent"; fi
done

command -v Xvfb >/dev/null && ok "Xvfb : présent" || inf "Xvfb : absent (pas nécessaire avec Docker)"

echo "== Ressources"
inf "mémoire : $(free -g 2>/dev/null | awk '/Mem:/{print $2" Go au total, "$7" Go disponibles"}')"
for d in "$HOME" /var/lib /; do inf "disque $d : $(df -h "$d" 2>/dev/null | awk 'NR==2{print $4" libres sur "$2}')"; done

echo "== Réseau (codes HTTP)"
for u in https://www.google.com/travel/flights https://huggingface.co https://download.docker.com \
         https://registry-1.docker.io/v2/ https://nvidia.github.io https://github.com https://www.yuldeals.com; do
  code=$(curl -s -o /dev/null -m 15 -w '%{http_code}' "$u" 2>/dev/null)
  case "$code" in 2*|3*|401) ok "$u → $code" ;; *) no "$u → ${code:-aucune réponse}" ;; esac
done
[ -n "${http_proxy:-}${https_proxy:-}${HTTPS_PROXY:-}" ] && inf "proxy configuré : ${https_proxy:-${HTTPS_PROXY:-$http_proxy}}"
echo "== Fin du diagnostic"
