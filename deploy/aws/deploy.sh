#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
if [[ ! -s .env || ! -s backend/.env ]]; then
  echo "Missing .env or backend/.env. Copy the example files and configure secrets first." >&2
  exit 1
fi
chmod 600 .env backend/.env
docker compose config --quiet
docker compose up -d --build --remove-orphans
docker compose ps
