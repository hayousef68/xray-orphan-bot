#!/usr/bin/env bash
# Uninstaller for Xray Orphan Bot.
#   bash /opt/xray-orphan-bot/uninstall.sh            # remove code + service, keep config/state
#   bash /opt/xray-orphan-bot/uninstall.sh --purge    # also remove config, state and the generated SSH key

set -euo pipefail

INSTALL_DIR="/opt/xray-orphan-bot"
CONFIG_DIR="/etc/xray-orphan-bot"
STATE_DIR="/var/lib/xray-orphan-bot"
SERVICE_NAME="xray-orphan-bot"
DEFAULT_KEY="/root/.ssh/id_ed25519_xray_orphan_bot"

PURGE=0
[ "${1:-}" = "--purge" ] && PURGE=1

[ "$(id -u)" -eq 0 ] || { echo "run as root (sudo)" >&2; exit 1; }

systemctl disable --now "$SERVICE_NAME" >/dev/null 2>&1 || true
rm -f "/etc/systemd/system/$SERVICE_NAME.service"
systemctl daemon-reload
systemctl reset-failed "$SERVICE_NAME" >/dev/null 2>&1 || true
rm -rf "$INSTALL_DIR"

if [ "$PURGE" = "1" ]; then
  rm -rf "$CONFIG_DIR" "$STATE_DIR"
  if [ -f "$DEFAULT_KEY" ]; then
    PUB="$(cat "$DEFAULT_KEY.pub" 2>/dev/null || true)"
    if [ -n "$PUB" ] && [ -f /root/.ssh/authorized_keys ]; then
      grep -vF "$PUB" /root/.ssh/authorized_keys > /tmp/authorized_keys.tmp 2>/dev/null || true
      mv /tmp/authorized_keys.tmp /root/.ssh/authorized_keys
      chmod 600 /root/.ssh/authorized_keys
    fi
    rm -f "$DEFAULT_KEY" "$DEFAULT_KEY.pub"
  fi
  echo "Xray Orphan Bot removed (config, state and SSH key purged)."
else
  echo "Xray Orphan Bot removed. Config kept at $CONFIG_DIR (use --purge to delete it)."
fi
