#!/usr/bin/env bash
set -euo pipefail

# Ubuntu 22.04/24.04 EC2 bootstrap. Run as ubuntu:
# bash deploy/aws/bootstrap-ubuntu.sh
APP_DIR=/opt/sophia
REPO_URL="${SOPHIA_REPO_URL:-https://github.com/IAPFSAI-Technologies/sophia.git}"
BRANCH="${SOPHIA_BRANCH:-main}"

if [[ $EUID -eq 0 ]]; then
  echo "Run as the ubuntu user, not root." >&2
  exit 1
fi

sudo apt-get update
sudo apt-get install -y ca-certificates curl git jq awscli
sudo install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg | sudo gpg --dearmor --yes -o /etc/apt/keyrings/docker.gpg
sudo chmod a+r /etc/apt/keyrings/docker.gpg
. /etc/os-release
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu ${VERSION_CODENAME} stable" | sudo tee /etc/apt/sources.list.d/docker.list >/dev/null
sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo usermod -aG docker "$USER"

if [[ ! -d "$APP_DIR/.git" ]]; then
  sudo git clone --branch "$BRANCH" --depth 1 "$REPO_URL" "$APP_DIR"
  sudo chown -R "$USER":"$USER" "$APP_DIR"
else
  git -C "$APP_DIR" fetch origin "$BRANCH"
  git -C "$APP_DIR" checkout "$BRANCH"
  git -C "$APP_DIR" pull --ff-only origin "$BRANCH"
fi

cd "$APP_DIR"
[[ -f .env ]] || cp .env.example .env
[[ -f backend/.env ]] || cp backend/.env.example backend/.env
chmod 600 .env backend/.env

# Small swap file helps builds and low-traffic pilot workloads; it is not a
# substitute for RAM. The recommended starting host is 4 GiB RAM.
if ! sudo swapon --show | grep -q /swapfile; then
  sudo fallocate -l 2G /swapfile || sudo dd if=/dev/zero of=/swapfile bs=1M count=2048
  sudo chmod 600 /swapfile
  sudo mkswap /swapfile
  sudo swapon /swapfile
  echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
fi

echo "Bootstrap complete. Edit $APP_DIR/.env and $APP_DIR/backend/.env before deployment."
echo "Log out/in once so Docker group membership takes effect."
