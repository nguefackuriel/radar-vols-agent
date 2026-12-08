#!/usr/bin/env bash
# Installe Docker Engine + le NVIDIA Container Toolkit (accès au GPU depuis les conteneurs).
# Demande sudo. Ubuntu 22.04/24.04/26.04 et Debian ; RHEL/Rocky/Alma/Fedora en mode dnf.
# Usage : bash scripts/install-docker.sh
# Commandes reprises des guides officiels de Docker et de NVIDIA.
set -euo pipefail
say() { printf '\n==> %s\n' "$*"; }
die() { printf '\n✘ %s\n' "$*" >&2; exit 1; }

if [ -f /.dockerenv ] || [ -f /run/.containerenv ] || [ -n "${KUBERNETES_SERVICE_HOST:-}" ] \
   || ! grep -qxE 'systemd|init' /proc/1/comm 2>/dev/null; then
  die "Ce terminal tourne déjà dans un conteneur (processus 1 : $(cat /proc/1/comm 2>/dev/null)).
   Docker ne peut pas y fonctionner (pas de systemd ni de droits sur le noyau).
   Utilise la version sans Docker : bash scripts/setup-local.sh"
fi
[ "$(id -u)" -eq 0 ] && die "Lance ce script avec ton compte (pas en root) : il appelle sudo lui-même."
sudo -v || die "sudo est nécessaire pour installer Docker."
command -v nvidia-smi >/dev/null || die "Pilote NVIDIA absent (nvidia-smi introuvable) : à installer d'abord, en général par l'admin."
. /etc/os-release

if command -v apt-get >/dev/null; then
  case "$ID" in ubuntu) DIST=ubuntu; SUITE="${UBUNTU_CODENAME:-$VERSION_CODENAME}" ;;
                debian) DIST=debian; SUITE="$VERSION_CODENAME" ;;
                *) if [ -n "${UBUNTU_CODENAME:-}" ]; then DIST=ubuntu; SUITE="$UBUNTU_CODENAME"
                   else die "Distribution $PRETTY_NAME non prévue : envoie-moi la sortie de scripts/check-server.sh"; fi ;; esac

  conflicts=$(dpkg -l docker.io docker-compose docker-compose-v2 docker-doc docker-buildx podman-docker 2>/dev/null \
              | awk '/^ii/{print $2}' | xargs || true)
  [ -n "$conflicts" ] && die "Paquets déjà installés qui entrent en conflit avec Docker : $conflicts
   Sur un serveur partagé, vérifie avec l'admin avant de les retirer (sudo apt remove $conflicts)."

  say "Dépôt officiel de Docker ($DIST $SUITE)"
  sudo apt-get update
  sudo apt-get install -y ca-certificates curl gnupg2
  sudo install -m 0755 -d /etc/apt/keyrings
  sudo curl -fsSL "https://download.docker.com/linux/$DIST/gpg" -o /etc/apt/keyrings/docker.asc
  sudo chmod a+r /etc/apt/keyrings/docker.asc
  sudo tee /etc/apt/sources.list.d/docker.sources >/dev/null <<SRC
Types: deb
URIs: https://download.docker.com/linux/$DIST
Suites: $SUITE
Components: stable
Architectures: $(dpkg --print-architecture)
Signed-By: /etc/apt/keyrings/docker.asc
SRC

  say "Dépôt du NVIDIA Container Toolkit"
  curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey \
    | sudo gpg --batch --yes --dearmor -o /usr/share/keyrings/nvidia-container-toolkit-keyring.gpg
  curl -s -L https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list \
    | sed 's#deb https://#deb [signed-by=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg] https://#g' \
    | sudo tee /etc/apt/sources.list.d/nvidia-container-toolkit.list >/dev/null

  say "Installation"
  sudo apt-get update
  sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin \
                          nvidia-container-toolkit

elif command -v dnf >/dev/null; then
  case "$ID" in fedora) REPO=https://download.docker.com/linux/fedora/docker-ce.repo ;;
                rhel)   REPO=https://download.docker.com/linux/rhel/docker-ce.repo ;;
                *)      REPO=https://download.docker.com/linux/centos/docker-ce.repo ;; esac
  say "Dépôts de Docker et du NVIDIA Container Toolkit ($PRETTY_NAME)"
  sudo dnf install -y dnf-plugins-core curl
  sudo dnf config-manager --add-repo "$REPO" 2>/dev/null || sudo dnf config-manager addrepo --from-repofile="$REPO"
  curl -s -L https://nvidia.github.io/libnvidia-container/stable/rpm/nvidia-container-toolkit.repo \
    | sudo tee /etc/yum.repos.d/nvidia-container-toolkit.repo >/dev/null
  say "Installation"
  sudo dnf install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin \
                      nvidia-container-toolkit
else
  die "Ni apt ni dnf : envoie-moi la sortie de scripts/check-server.sh"
fi

say "Docker utilise le GPU (nvidia-ctk)"
sudo nvidia-ctk runtime configure --runtime=docker
sudo systemctl enable docker >/dev/null 2>&1 || true
sudo systemctl restart docker

say "Ton compte dans le groupe docker (docker sans sudo, après reconnexion)"
sudo usermod -aG docker "$USER"

say "Tests"
sudo docker run --rm hello-world >/dev/null && echo "✔ Docker fonctionne"
sudo docker run --rm --gpus all ubuntu:24.04 nvidia-smi -L && echo "✔ les conteneurs voient le GPU"
sudo docker compose version

cat <<'FIN'

Installation terminée. Déconnecte-toi puis reconnecte-toi au serveur (pour le groupe docker),
vérifie avec « docker ps » (sans sudo), puis reprends l'installation de l'agent (README).
FIN
