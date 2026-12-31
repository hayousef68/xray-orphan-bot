#!/usr/bin/env bash
# Update Xray Orphan Bot to the latest version on GitHub.
#
#   curl -fsSL "https://raw.githubusercontent.com/hayousef68/xray-orphan-bot/main/update.sh" | sudo bash
#
# Downloads a fresh copy of install.sh (with a cache-busting query so GitHub's
# CDN never serves an old version), then runs it. The installer keeps the
# existing config in /etc/xray-orphan-bot/config.env, replaces the code and
# restarts the systemd service.

set -euo pipefail

[ "$(id -u)" -eq 0 ] || { echo "ERROR: run as root (use sudo)" >&2; exit 1; }

BASE_URL="https://raw.githubusercontent.com/hayousef68/xray-orphan-bot/main"
TMP="$(mktemp)"
trap 'rm -f "$TMP"' EXIT

echo "==> fetching latest installer"
if ! curl -fsSL "${BASE_URL}/install.sh?t=$(date +%s)" -o "$TMP"; then
  echo "ERROR: could not download install.sh from GitHub" >&2
  exit 1
fi

bash "$TMP" "$@"
