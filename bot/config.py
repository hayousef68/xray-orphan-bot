"""Configuration loading for Xray Orphan Bot.

Values are read from an env-style file (KEY=VALUE) and/or the process
environment. The file wins over the environment so a systemd unit can keep a
clean environment while ``config.env`` stays the single source of truth.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import List, Optional


class ConfigError(ValueError):
    """Raised when the configuration is missing or malformed."""


@dataclass
class Config:
    bot_token: str
    admin_ids: List[int] = field(default_factory=list)
    ssh_host: str = "127.0.0.1"
    ssh_port: int = 22
    ssh_user: str = "root"
    ssh_password: str = ""
    ssh_key: str = ""
    ssh_key_passphrase: str = ""
    ssh_timeout: int = 25
    state_dir: str = "/var/lib/xray-orphan-bot"

    @property
    def uses_key(self) -> bool:
        return bool(self.ssh_key)


def parse_env_text(text: str) -> dict:
    """Parse a simple KEY=VALUE file.

    Supports comments, blank lines, optional single/double quotes around the
    value and ignores malformed lines instead of crashing the bot at boot.
    """
    result = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if key:
            result[key] = value
    return result


def _parse_admins(raw: str) -> List[int]:
    admins: List[int] = []
    for part in raw.replace(";", ",").split(","):
        part = part.strip()
        if not part:
            continue
        if not part.lstrip("-").isdigit():
            raise ConfigError("ADMIN_IDS contains a non-numeric id: %r" % part)
        admins.append(int(part))
    return admins


def _parse_int(env: dict, key: str, default: int) -> int:
    raw = (env.get(key) or "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigError("%s must be an integer, got %r" % (key, raw)) from exc


def load_config(path: Optional[str] = None) -> Config:
    env = dict(os.environ)
    if path:
        try:
            with open(path, "r", encoding="utf-8") as fh:
                env.update(parse_env_text(fh.read()))
        except OSError as exc:
            raise ConfigError("cannot read config file %s: %s" % (path, exc)) from exc

    token = (env.get("BOT_TOKEN") or "").strip()
    if not token:
        raise ConfigError("BOT_TOKEN is not configured")
    if ":" not in token:
        raise ConfigError("BOT_TOKEN does not look like a Telegram bot token")

    admins = _parse_admins(env.get("ADMIN_IDS") or "")
    if not admins:
        raise ConfigError("ADMIN_IDS is not configured (at least one numeric Telegram user id is required)")

    ssh_key = (env.get("SSH_KEY") or "").strip()
    ssh_password = env.get("SSH_PASSWORD") or ""
    if not ssh_key and not ssh_password:
        raise ConfigError("either SSH_KEY or SSH_PASSWORD must be configured")

    return Config(
        bot_token=token,
        admin_ids=admins,
        ssh_host=(env.get("SSH_HOST") or "127.0.0.1").strip(),
        ssh_port=_parse_int(env, "SSH_PORT", 22),
        ssh_user=(env.get("SSH_USER") or "root").strip(),
        ssh_password=ssh_password,
        ssh_key=ssh_key,
        ssh_key_passphrase=env.get("SSH_KEY_PASSPHRASE") or "",
        ssh_timeout=_parse_int(env, "SSH_TIMEOUT", 25),
        state_dir=(env.get("STATE_DIR") or "/var/lib/xray-orphan-bot").strip(),
    )
