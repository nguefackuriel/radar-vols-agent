#!/usr/bin/env bash
# Install Docker Engine + the NVIDIA Container Toolkit (GPU access from containers).
# Needs sudo. Ubuntu 22.04/24.04/26.04 and Debian; RHEL/Rocky/Alma/Fedora with dnf.
# Usage: bash scripts/install-docker.sh
# Commands follow the official Docker and NVIDIA install guides.
set -euo pipefail
say() { printf '\n==> %s\n' "$*"; }
die() { printf '\n✘ %s\n' "$*" >&2; exit 1; }

if [ -f /.dockerenv ] || [ -f /run/.containerenv ] || [ -n "${KUBERNETES_SERVICE_HOST:-}" ] \
   || ! grep -qxE 'systemd|init' /proc/1/comm 2>/dev/null; then
  die "This terminal already runs inside a container (process 1: $(cat /proc/1/comm 2>/dev/null)).
   Docker cannot work here (no systemd, no kernel rights).
   Use the setup without Docker: bash scripts/setup-local.sh"
fi
[ "$(id -u)" -eq 0 ] && die "Run this script with your own account (not root): it calls sudo itself."
sudo -v || die "sudo is needed to install Docker."
command -v nvidia-smi >/dev/null || die "NVIDIA driver missing (nvidia-smi not found): install it first, usually the admin does it."
. /etc/os-release

if command -v apt-get >/dev/null; then
  case "$ID" in ubuntu) DIST=ubuntu; SUITE="${UBUNTU_CODENAME:-$VERSION_CODENAME}" ;;
                debian) DIST=debian; SUITE="$VERSION_CODENAME" ;;
                *) if [ -n "${UBUNTU_CODENAME:-}" ]; then DIST=ubuntu; SUITE="$UBUNTU_CODENAME"
                   else die "Distribution $PRETTY_NAME not supported: share the output of scripts/check-server.sh"; fi ;; esac

  conflicts=$(dpkg -l docker.io docker-compose docker-compose-v2 docker-doc docker-buildx podman-docker 2>/dev/null \
              | awk '/^ii/{print $2}' | xargs || true)
  [ -n "$conflicts" ] && die "Packages already installed that conflict with Docker: $conflicts
   On a shared server, check with the admin before removing them (sudo apt remove $conflicts)."

  say "Official Docker repository ($DIST $SUITE)"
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

  say "NVIDIA Container Toolkit repository"
  curl -fsSL https://nvidia.github.io/libnvidia-container/gpgkey \
    | sudo gpg --batch --yes --dearmor -o /usr/share/keyrings/nvidia-container-toolkit-keyring.gpg
  curl -s -L https://nvidia.github.io/libnvidia-container/stable/deb/nvidia-container-toolkit.list \
    | sed 's#deb https://#deb [signed-by=/usr/share/keyrings/nvidia-container-toolkit-keyring.gpg] https://#g' \
    | sudo tee /etc/apt/sources.list.d/nvidia-container-toolkit.list >/dev/null

  say "Install"
  sudo apt-get update
  sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin \
                          nvidia-container-toolkit

elif command -v dnf >/dev/null; then
  case "$ID" in fedora) REPO=https://download.docker.com/linux/fedora/docker-ce.repo ;;
                rhel)   REPO=https://download.docker.com/linux/rhel/docker-ce.repo ;;
                *)      REPO=https://download.docker.com/linux/centos/docker-ce.repo ;; esac
  say "Docker and NVIDIA Container Toolkit repositories ($PRETTY_NAME)"
  sudo dnf install -y dnf-plugins-core curl
  sudo dnf config-manager --add-repo "$REPO" 2>/dev/null || sudo dnf config-manager addrepo --from-repofile="$REPO"
  curl -s -L https://nvidia.github.io/libnvidia-container/stable/rpm/nvidia-container-toolkit.repo \
    | sudo tee /etc/yum.repos.d/nvidia-container-toolkit.repo >/dev/null
  say "Install"
  sudo dnf install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin \
                      nvidia-container-toolkit
else
  die "Neither apt nor dnf: share the output of scripts/check-server.sh"
fi

say "Let Docker use the GPU (nvidia-ctk)"
sudo nvidia-ctk runtime configure --runtime=docker
sudo systemctl enable docker >/dev/null 2>&1 || true
sudo systemctl restart docker

say "Add your account to the docker group (docker without sudo, after you log in again)"
sudo usermod -aG docker "$USER"

say "Tests"
sudo docker run --rm hello-world >/dev/null && echo "✔ Docker works"
sudo docker run --rm --gpus all ubuntu:24.04 nvidia-smi -L && echo "✔ containers can see the GPU"
sudo docker compose version

cat <<'FIN'

Done. Log out and log in again (for the docker group), check with "docker ps"
(without sudo), then go on with the agent setup (README).
FIN
