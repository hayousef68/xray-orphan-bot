#!/usr/bin/env bash
# One-line installer for Xray Orphan Bot.
#
#   curl -fsSL https://raw.githubusercontent.com/hayousef68/xray-orphan-bot/main/install.sh \
#     | sudo bash -s -- --token '123456:ABC...' --admin 123456789
#
# Re-running the installer updates the code and keeps the existing config
# unless new values are passed.

set -euo pipefail

REPO_OWNER="hayousef68"
REPO_NAME="xray-orphan-bot"
BRANCH="main"
INSTALL_DIR="/opt/xray-orphan-bot"
CONFIG_DIR="/etc/xray-orphan-bot"
CONFIG_FILE="$CONFIG_DIR/config.env"
BOT_STATE_DIR="/var/lib/xray-orphan-bot"
SERVICE_NAME="xray-orphan-bot"
DEFAULT_KEY="/root/.ssh/id_ed25519_xray_orphan_bot"

BOT_TOKEN="${BOT_TOKEN:-}"
ADMIN_IDS="${ADMIN_IDS:-}"
SSH_HOST="${SSH_HOST:-}"
SSH_PORT="${SSH_PORT:-22}"
SSH_USER="${SSH_USER:-root}"
SSH_PASSWORD="${SSH_PASSWORD:-}"
SSH_KEY="${SSH_KEY:-}"
SSH_KEY_PASSPHRASE="${SSH_KEY_PASSPHRASE:-}"
SSH_TIMEOUT="${SSH_TIMEOUT:-25}"

die() { echo "ERROR: $*" >&2; exit 1; }
info() { echo "==> $*"; }

usage() {
  cat <<'EOF'
Usage: install.sh [options]

  --token <token>     Telegram bot token from @BotFather
  --admin <ids>       Comma-separated numeric Telegram user ids allowed to use the bot
  --host <host>       SSH host the bot connects to (default: 127.0.0.1, local)
  --port <port>       SSH port (default: 22)
  --user <user>       SSH user (default: root)
  --password <pass>   SSH password (prefer --key or the auto-generated local key)
  --key <path>        Path to an SSH private key on this server
  --no-local-key      Do not auto-generate/install a local SSH key
  -h, --help          Show this help

Environment variables BOT_TOKEN, ADMIN_IDS, SSH_HOST, SSH_PORT, SSH_USER,
SSH_PASSWORD, SSH_KEY are accepted as well.
EOF
}

while [ $# -gt 0 ]; do
  case "$1" in
    --token) BOT_TOKEN="${2:-}"; shift 2 ;;
    --admin) ADMIN_IDS="${2:-}"; shift 2 ;;
    --host) SSH_HOST="${2:-}"; shift 2 ;;
    --port) SSH_PORT="${2:-}"; shift 2 ;;
    --user) SSH_USER="${2:-}"; shift 2 ;;
    --password) SSH_PASSWORD="${2:-}"; shift 2 ;;
    --key) SSH_KEY="${2:-}"; shift 2 ;;
    --no-local-key) NO_LOCAL_KEY=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) die "unknown argument: $1 (use --help)" ;;
  esac
done

[ "$(id -u)" -eq 0 ] || die "this installer must run as root (use sudo)"

# --- 1. validate / decide credentials ---------------------------------------
if [ -f "$CONFIG_FILE" ]; then
  # keep existing values when re-running without arguments
  if [ -z "$BOT_TOKEN" ]; then BOT_TOKEN="$(grep -E '^BOT_TOKEN=' "$CONFIG_FILE" | head -1 | cut -d= -f2- || true)"; fi
  if [ -z "$ADMIN_IDS" ]; then ADMIN_IDS="$(grep -E '^ADMIN_IDS=' "$CONFIG_FILE" | head -1 | cut -d= -f2- || true)"; fi
fi
[ -n "$BOT_TOKEN" ] || die "BOT_TOKEN is required (pass --token or set BOT_TOKEN)"
case "$BOT_TOKEN" in *:* ) ;; *) die "BOT_TOKEN does not look like a Telegram bot token" ;; esac
[ -n "$ADMIN_IDS" ] || die "ADMIN_IDS is required (pass --admin <numeric telegram id>)"
echo "$ADMIN_IDS" | grep -qE '^[0-9]+([,; ][0-9]+)*$' || die "ADMIN_IDS must be numeric ids separated by commas"

# --- 2. dependencies ----------------------------------------------------------
if ! command -v python3 >/dev/null 2>&1; then
  info "installing python3"
  apt-get update -qq
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3 python3-venv python3-pip curl tar openssh-client
fi
if ! python3 -c 'import venv' >/dev/null 2>&1; then
  info "installing python3-venv"
  apt-get update -qq
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3-venv
fi
command -v curl >/dev/null 2>&1 || { apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq curl; }
command -v tar >/dev/null 2>&1 || { apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq tar; }

# --- 3. fetch source ------------------------------------------------------------
SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CLEANUP_TMP=""
if [ -f "$SRC_DIR/bot/main.py" ] && [ -f "$SRC_DIR/requirements.txt" ]; then
  SRC="$SRC_DIR"
  info "using local source: $SRC"
else
  CLEANUP_TMP="$(mktemp -d)"
  trap '[ -n "$CLEANUP_TMP" ] && rm -rf "$CLEANUP_TMP"' EXIT
  info "downloading source from GitHub"
  curl -fsSL "https://github.com/$REPO_OWNER/$REPO_NAME/archive/refs/heads/$BRANCH.tar.gz" -o "$CLEANUP_TMP/src.tar.gz" \
    || die "could not download source archive from GitHub"
  tar xzf "$CLEANUP_TMP/src.tar.gz" -C "$CLEANUP_TMP"
  SRC="$CLEANUP_TMP/$REPO_NAME-$BRANCH"
  [ -f "$SRC/bot/main.py" ] || die "downloaded archive does not contain bot/main.py"
fi

# --- 4. install files -------------------------------------------------------------
info "installing application to $INSTALL_DIR"
mkdir -p "$INSTALL_DIR"
if [ "$SRC" != "$INSTALL_DIR" ]; then
  rm -rf "$INSTALL_DIR/bot"
  cp -a "$SRC/bot" "$INSTALL_DIR/bot"
  cp -a "$SRC/requirements.txt" "$INSTALL_DIR/requirements.txt"
  [ -f "$SRC/install.sh" ] && cp -a "$SRC/install.sh" "$INSTALL_DIR/install.sh"
  [ -f "$SRC/uninstall.sh" ] && cp -a "$SRC/uninstall.sh" "$INSTALL_DIR/uninstall.sh"
  [ -f "$SRC/README.md" ] && cp -a "$SRC/README.md" "$INSTALL_DIR/README.md"
  [ -d "$SRC/systemd" ] && cp -a "$SRC/systemd" "$INSTALL_DIR/systemd"
fi

info "creating virtualenv and installing dependencies"
if [ ! -x "$INSTALL_DIR/.venv/bin/python" ]; then
  python3 -m venv "$INSTALL_DIR/.venv"
fi
"$INSTALL_DIR/.venv/bin/pip" install --quiet --disable-pip-version-check -r "$INSTALL_DIR/requirements.txt"

# --- 5. local SSH key (bot connects to this server over SSH) ------------------------
NO_LOCAL_KEY="${NO_LOCAL_KEY:-0}"
if [ -z "$SSH_HOST" ]; then SSH_HOST="127.0.0.1"; fi
IS_LOCAL=0
case "$SSH_HOST" in 127.0.0.1|localhost|::1) IS_LOCAL=1 ;; esac
if [ "$IS_LOCAL" = "1" ] && [ "$NO_LOCAL_KEY" != "1" ] && [ -z "$SSH_PASSWORD" ] && [ -z "$SSH_KEY" ]; then
  info "setting up a dedicated SSH key for the bot (root@127.0.0.1)"
  mkdir -p /root/.ssh && chmod 700 /root/.ssh
  if [ ! -f "$DEFAULT_KEY" ]; then
    ssh-keygen -q -t ed25519 -N "" -f "$DEFAULT_KEY" -C "xray-orphan-bot"
  fi
  chmod 600 "$DEFAULT_KEY"
  PUB="$(cat "$DEFAULT_KEY.pub")"
  touch /root/.ssh/authorized_keys && chmod 600 /root/.ssh/authorized_keys
  grep -qsF "$PUB" /root/.ssh/authorized_keys || printf '%s\n' "$PUB" >> /root/.ssh/authorized_keys
  SSH_KEY="$DEFAULT_KEY"
  SSH_USER="root"
fi
if [ -z "$SSH_KEY" ] && [ -z "$SSH_PASSWORD" ]; then
  die "no SSH credential: pass --password, --key or allow the local key setup"
fi

# --- 6. write config ----------------------------------------------------------------
info "writing configuration to $CONFIG_FILE"
mkdir -p "$CONFIG_DIR" "$BOT_STATE_DIR"
chmod 700 "$CONFIG_DIR" "$BOT_STATE_DIR"
export BOT_TOKEN ADMIN_IDS SSH_HOST SSH_PORT SSH_USER SSH_PASSWORD SSH_KEY SSH_KEY_PASSPHRASE SSH_TIMEOUT BOT_STATE_DIR
python3 - "$CONFIG_FILE" <<'PY'
import os, sys
path = sys.argv[1]
existing = {}
if os.path.exists(path):
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                existing[k.strip()] = v.strip()
new = dict(existing)
new["BOT_TOKEN"] = os.environ["BOT_TOKEN"].strip()
new["ADMIN_IDS"] = ",".join(x.strip() for x in os.environ["ADMIN_IDS"].replace(";", ",").replace(" ", ",").split(",") if x.strip())
new["SSH_HOST"] = os.environ["SSH_HOST"].strip() or "127.0.0.1"
new["SSH_PORT"] = os.environ["SSH_PORT"].strip() or "22"
new["SSH_USER"] = os.environ["SSH_USER"].strip() or "root"
new["SSH_TIMEOUT"] = os.environ["SSH_TIMEOUT"].strip() or "25"
new["STATE_DIR"] = os.environ["BOT_STATE_DIR"].strip() or "/var/lib/xray-orphan-bot"
if os.environ.get("SSH_PASSWORD"):
    new["SSH_PASSWORD"] = os.environ["SSH_PASSWORD"]
if os.environ.get("SSH_KEY"):
    new["SSH_KEY"] = os.environ["SSH_KEY"]
if os.environ.get("SSH_KEY_PASSPHRASE"):
    new["SSH_KEY_PASSPHRASE"] = os.environ["SSH_KEY_PASSPHRASE"]
order = ["BOT_TOKEN", "ADMIN_IDS", "SSH_HOST", "SSH_PORT", "SSH_USER", "SSH_PASSWORD",
         "SSH_KEY", "SSH_KEY_PASSPHRASE", "SSH_TIMEOUT", "STATE_DIR"]
with open(path, "w", encoding="utf-8") as fh:
    fh.write("# Xray Orphan Bot configuration (keep this file private)\n")
    for k in order:
        if k in new and new[k] != "":
            fh.write("%s=%s\n" % (k, new[k]))
    for k, v in new.items():
        if k not in order and v != "":
            fh.write("%s=%s\n" % (k, v))
os.chmod(path, 0o600)
PY

# --- 7. sanity check: SSH reachability --------------------------------------------
info "testing SSH connection to $SSH_USER@$SSH_HOST:$SSH_PORT"
if [ -n "$SSH_KEY" ]; then
  SSH_OPTS=(-i "$SSH_KEY" -o BatchMode=yes -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new -o ConnectTimeout=10 -p "$SSH_PORT")
else
  SSH_OPTS=(-o BatchMode=yes -o StrictHostKeyChecking=accept-new -o ConnectTimeout=10 -p "$SSH_PORT")
fi
if command -v ssh >/dev/null 2>&1; then
  if ! ssh "${SSH_OPTS[@]}" "$SSH_USER@$SSH_HOST" "true" >/dev/null 2>&1; then
    echo "WARNING: SSH connection test failed; the bot may not be able to reach the server." >&2
    echo "         Check SSH key/password, port and that sshd allows root login." >&2
  else
    info "SSH connection OK"
  fi
fi

# --- 8. systemd unit ------------------------------------------------------------------
info "installing systemd service"
cat > "/etc/systemd/system/$SERVICE_NAME.service" <<EOF
[Unit]
Description=Xray Orphan Bot (Telegram -> SSH)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=$INSTALL_DIR
ExecStart=$INSTALL_DIR/.venv/bin/python -m bot.main --config $CONFIG_FILE
Environment=PYTHONUNBUFFERED=1
Restart=always
RestartSec=5
NoNewPrivileges=true

[Install]
WantedBy=multi-user.target
EOF

systemctl daemon-reload
systemctl enable "$SERVICE_NAME" >/dev/null 2>&1 || true
systemctl restart "$SERVICE_NAME"
sleep 2
if systemctl is-active --quiet "$SERVICE_NAME"; then
  info "service is running"
else
  echo "ERROR: service failed to start; recent logs:" >&2
  journalctl -u "$SERVICE_NAME" -n 25 --no-pager >&2 || true
  exit 1
fi

cat <<EOF

  Xray Orphan Bot installed successfully.

  Service : $SERVICE_NAME (systemd, enabled)
  Config  : $CONFIG_FILE
  Logs    : journalctl -u $SERVICE_NAME -f
  Update  : re-run this installer
  Remove  : bash $INSTALL_DIR/uninstall.sh

  Open Telegram, send /start to your bot and press "اسکن سرور".
EOF
