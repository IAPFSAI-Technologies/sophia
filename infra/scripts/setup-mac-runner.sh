#!/usr/bin/env bash
set -euo pipefail

# Sets up and starts a local GitHub Actions self-hosted runner on macOS (ARM64).
# Usage:
#   bash infra/scripts/setup-mac-runner.sh <REGISTRATION_TOKEN>
# Or if `gh` is authenticated with admin access on IAPFSAI-Technologies/sophia:
#   bash infra/scripts/setup-mac-runner.sh

REPO="IAPFSAI-Technologies/sophia"
RUNNER_DIR="${RUNNER_DIR:-$HOME/actions-runner-sophia}"
RUNNER_VERSION="${RUNNER_VERSION:-2.329.0}"
RUNNER_NAME="${RUNNER_NAME:-mac-local-sophia}"
RUNNER_LABELS="${RUNNER_LABELS:-self-hosted,macOS,ARM64}"

ARCH="$(uname -m)"
if [[ "$ARCH" != "arm64" ]]; then
  echo "Expected arm64 Mac; got $ARCH. Adjust archive name accordingly." >&2
  exit 1
fi

TOKEN="${1:-}"
if [[ -z "$TOKEN" ]]; then
  if command -v gh >/dev/null 2>&1; then
    echo "Fetching short-lived registration token via gh CLI..."
    TOKEN="$(gh api -X POST "repos/${REPO}/actions/runners/registration-token" --jq .token)"
  else
    echo "Usage: $0 <GITHUB_RUNNER_REGISTRATION_TOKEN>" >&2
    echo "Get a token at: https://github.com/${REPO}/settings/actions/runners/new" >&2
    exit 1
  fi
fi

mkdir -p "$RUNNER_DIR"
cd "$RUNNER_DIR"

if [[ ! -f "./config.sh" ]]; then
  ARCHIVE="actions-runner-osx-arm64-${RUNNER_VERSION}.tar.gz"
  URL="https://github.com/actions/runner/releases/download/v${RUNNER_VERSION}/${ARCHIVE}"
  echo "Downloading ${URL}..."
  curl -fsSL -o "$ARCHIVE" "$URL"
  tar xzf "$ARCHIVE"
  rm -f "$ARCHIVE"
fi

if [[ ! -f ".runner" ]]; then
  ./config.sh \
    --url "https://github.com/${REPO}" \
    --token "$TOKEN" \
    --name "$RUNNER_NAME" \
    --labels "$RUNNER_LABELS" \
    --unattended \
    --replace
fi

echo "Installing and starting runner as a macOS launchd service..."
./svc.sh install || true
./svc.sh start || true
./svc.sh status || true
