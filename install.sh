#!/usr/bin/env bash
# One-line installer for Xray Orphan Bot.
#
#   curl -fsSL https://raw.githubusercontent.com/hayousef68/xray-orphan-bot/main/install.sh | sudo bash
#
# The installer asks step by step for the Telegram bot token and the numeric
# admin id, validates the token with Telegram, saves everything to
# /etc/xray-orphan-bot/config.env and starts the service.
# For unattended installs pass --token and --admin (or env BOT_TOKEN/ADMIN_IDS).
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
Run without arguments for the interactive install (asks for the bot token and
admin id step by step, validates the token and saves everything automatically):

  curl -fsSL https://raw.githubusercontent.com/hayousef68/xray-orphan-bot/main/install.sh | sudo bash

Options (for unattended installs):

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

# --- 1. credentials: flags/env, existing config, or interactive prompt ------------
can_prompt() {
  [ -e /dev/tty ] && ( : </dev/tty ) 2>/dev/null && ( : >/dev/tty ) 2>/dev/null
}

ask() {
  # ask VAR "prompt" [silent]
  local __var="$1" __prompt="$2" __silent="${3:-}"
  local __val=""
  if [ "$__silent" = "silent" ]; then
    IFS= read -rs -p "$__prompt" __val < /dev/tty || return 1
    printf '\n' > /dev/tty
  else
    IFS= read -r -p "$__prompt" __val < /dev/tty || return 1
  fi
  printf -v "$__var" '%s' "$__val"
}

telegram_bot_username() {
  # prints the bot username when the token is valid, empty otherwise
  python3 - "$1" <<'PY' 2>/dev/null || true
import json, sys, urllib.request
token = sys.argv[1]
try:
    with urllib.request.urlopen("https://api.telegram.org/bot%s/getMe" % token, timeout=15) as resp:
        data = json.loads(resp.read().decode("utf-8", "replace"))
    if data.get("ok"):
        print((data.get("result") or {}).get("username", ""))
except Exception:
    pass
PY
}

send_test_message() {
  python3 - "$1" "$2" <<'PY' 2>/dev/null
import json, sys, urllib.parse, urllib.request
token, chat = sys.argv[1], sys.argv[2]
payload = urllib.parse.urlencode({
    "chat_id": chat,
    "text": "✅ ربات Xray Orphan Bot نصب و فعال شد.\nبرای شروع /start را بفرست.",
}).encode("utf-8")
try:
    req = urllib.request.Request("https://api.telegram.org/bot%s/sendMessage" % token, data=payload)
    with urllib.request.urlopen(req, timeout=15) as resp:
        body = json.loads(resp.read().decode("utf-8", "replace"))
    sys.exit(0 if body.get("ok") else 1)
except Exception:
    sys.exit(1)
PY
}

if [ -f "$CONFIG_FILE" ]; then
  # keep existing values when re-running without arguments
  if [ -z "$BOT_TOKEN" ]; then BOT_TOKEN="$(grep -E '^BOT_TOKEN=' "$CONFIG_FILE" | head -1 | cut -d= -f2- || true)"; fi
  if [ -z "$ADMIN_IDS" ]; then ADMIN_IDS="$(grep -E '^ADMIN_IDS=' "$CONFIG_FILE" | head -1 | cut -d= -f2- || true)"; fi
fi

TOKEN_RE='^[0-9]{5,}:[A-Za-z0-9_-]{20,}$'

if [ -z "$BOT_TOKEN" ]; then
  can_prompt || die "BOT_TOKEN is required in non-interactive mode (pass --token or set BOT_TOKEN)"
  echo
  info "گام ۱ از ۲ — توکن ربات تلگرام"
  echo "  توکن را از @BotFather در تلگرام بگیر (فرمت: 123456789:AA...)." > /dev/tty
  tries=0
  while true; do
    ask BOT_TOKEN "  توکن ربات: " || die "aborted by user"
    BOT_TOKEN="$(printf '%s' "$BOT_TOKEN" | tr -d '[:space:]')"
    if ! printf '%s' "$BOT_TOKEN" | grep -qE "$TOKEN_RE"; then
      echo "  ⚠️ فرمت توکن درست نیست؛ دوباره وارد کن." >&2
      tries=$((tries + 1))
      [ "$tries" -ge 3 ] && die "too many invalid token attempts"
      continue
    fi
    BOT_USERNAME="$(telegram_bot_username "$BOT_TOKEN")"
    if [ -n "$BOT_USERNAME" ]; then
      info "توکن معتبر است — ربات: @${BOT_USERNAME}"
      break
    fi
    echo "  ⚠️ تلگرام این توکن را نپذیرفت (getMe ناموفق). دوباره وارد کن یا Ctrl+C بزن." >&2
    tries=$((tries + 1))
    [ "$tries" -ge 3 ] && die "too many invalid token attempts"
  done
fi
printf '%s' "$BOT_TOKEN" | grep -qE "$TOKEN_RE" || die "BOT_TOKEN does not look like a Telegram bot token"

if [ -z "$ADMIN_IDS" ]; then
  can_prompt || die "ADMIN_IDS is required in non-interactive mode (pass --admin <numeric telegram id>)"
  echo
  info "گام ۲ از ۲ — آی‌دی عددی تلگرام (Admin)"
  echo "  برای گرفتن آی‌دی عددی خودت، در تلگرام به @userinfobot پیام بده." > /dev/tty
  tries=0
  while true; do
    ask ADMIN_IDS "  آی‌دی عددی تلگرام (چند نفر: با کاما جدا کن): " || die "aborted by user"
    ADMIN_IDS="$(printf '%s' "$ADMIN_IDS" | tr -d '[:space:]' | tr ';' ',')"
    if printf '%s' "$ADMIN_IDS" | grep -qE '^[0-9]+(,[0-9]+)*$'; then
      break
    fi
    echo "  ⚠️ فقط عدد مجاز است (مثلاً 123456789 یا 111,222)." >&2
    tries=$((tries + 1))
    [ "$tries" -ge 3 ] && die "too many invalid admin id attempts"
  done
fi
printf '%s' "$ADMIN_IDS" | grep -qE '^[0-9]+([,; ][0-9]+)*$' || die "ADMIN_IDS must be numeric ids separated by commas"
if [ -z "${BOT_USERNAME:-}" ]; then
  BOT_USERNAME="$(telegram_bot_username "$BOT_TOKEN" || true)"
fi

# --- 2. dependencies ----------------------------------------------------------
if ! command -v python3 >/dev/null 2>&1; then
  info "installing python3"
  apt-get update -qq </dev/null
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3 python3-venv python3-pip curl tar openssh-client </dev/null
fi
if ! python3 -c 'import venv' >/dev/null 2>&1; then
  info "installing python3-venv"
  apt-get update -qq </dev/null
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3-venv </dev/null
fi
command -v curl >/dev/null 2>&1 || { apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq curl </dev/null; }
command -v tar >/dev/null 2>&1 || { apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq tar </dev/null; }

# --- 3. fetch source ------------------------------------------------------------
# When the script is piped into bash, BASH_SOURCE is unset; fall back to $0.
SELF="${BASH_SOURCE[0]:-$0}"
SRC_DIR="$(cd "$(dirname "$SELF")" 2>/dev/null && pwd || pwd)"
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
"$INSTALL_DIR/.venv/bin/pip" install --quiet --disable-pip-version-check -r "$INSTALL_DIR/requirements.txt" </dev/null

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
  # -n is important: when this installer is piped into bash, stdin is the rest
  # of the script and ssh must never read from it.
  if ! ssh -n "${SSH_OPTS[@]}" "$SSH_USER@$SSH_HOST" "true" >/dev/null 2>&1; then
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
sleep 3
if systemctl is-active --quiet "$SERVICE_NAME"; then
  info "service is running"
else
  echo "ERROR: service failed to start; recent logs:" >&2
  journalctl -u "$SERVICE_NAME" -n 25 --no-pager >&2 || true
  exit 1
fi

# --- 9. notify the admin on Telegram (best effort) -------------------------------------
FIRST_ADMIN="${ADMIN_IDS%%,*}"
FIRST_ADMIN="$(printf '%s' "$FIRST_ADMIN" | tr -d ' ;')"
if send_test_message "$BOT_TOKEN" "$FIRST_ADMIN"; then
  info "پیام تست در تلگرام برای admin ارسال شد ✅"
  MSG_HINT="پیام تأیید به تلگرامت ارسال شد؛ همان‌جا /start را بزن و «🔍 اسکن سرور» را انتخاب کن."
else
  echo "WARNING: test message was not delivered (probably you have not started the bot yet)." >&2
  MSG_HINT="در تلگرام ربات را باز کن، /start بزن و «🔍 اسکن سرور» را انتخاب کن."
fi

BOT_LABEL="${BOT_USERNAME:+@$BOT_USERNAME}"
[ -n "$BOT_LABEL" ] || BOT_LABEL="your bot"
cat <<EOF

  ✅ Xray Orphan Bot installed successfully.

  Bot     : $BOT_LABEL
  Admins  : $ADMIN_IDS
  Service : $SERVICE_NAME (systemd, enabled)
  Config  : $CONFIG_FILE (saved automatically, mode 600)
  Logs    : journalctl -u $SERVICE_NAME -f
  Update  : re-run this installer
  Remove  : bash $INSTALL_DIR/uninstall.sh

  $MSG_HINT
EOF
