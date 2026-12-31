"""Minimal SSH transport built on paramiko.

Every remote action is a self-contained script piped through
``base64 -d | <interpreter> -`` so there is no shell quoting layer to get
wrong, and stdout is parsed for the ``===JSON===`` marker.
"""

from __future__ import annotations

import base64
import json
import socket

import paramiko

from .config import Config


class SSHError(RuntimeError):
    """Raised when connecting or running a remote script fails."""


def parse_json_output(stdout: str) -> dict:
    """Extract the JSON document printed after the ===JSON=== marker."""
    marker = "===JSON==="
    idx = stdout.rfind(marker)
    if idx < 0:
        raise SSHError("remote script produced no JSON output: %r" % stdout[-300:])
    payload = stdout[idx + len(marker):].strip()
    try:
        return json.loads(payload)
    except ValueError as exc:
        raise SSHError("remote script returned invalid JSON: %s" % exc) from exc


class SSHTarget:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self._client = None

    def __enter__(self) -> "SSHTarget":
        self.connect()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def connect(self) -> None:
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        kwargs = dict(
            hostname=self.cfg.ssh_host,
            port=self.cfg.ssh_port,
            username=self.cfg.ssh_user,
            timeout=self.cfg.ssh_timeout,
            banner_timeout=self.cfg.ssh_timeout,
            auth_timeout=self.cfg.ssh_timeout,
            allow_agent=False,
            look_for_keys=False,
        )
        try:
            if self.cfg.ssh_key:
                kwargs["key_filename"] = self.cfg.ssh_key
                if self.cfg.ssh_key_passphrase:
                    kwargs["passphrase"] = self.cfg.ssh_key_passphrase
            else:
                kwargs["password"] = self.cfg.ssh_password
            client.connect(**kwargs)
        except paramiko.AuthenticationException as exc:
            client.close()
            raise SSHError("احراز هویت SSH ناموفق بود (%s@%s:%s): %s" % (
                self.cfg.ssh_user, self.cfg.ssh_host, self.cfg.ssh_port, exc)) from exc
        except (paramiko.SSHException, socket.error, OSError) as exc:
            client.close()
            raise SSHError("اتصال SSH برقرار نشد (%s@%s:%s): %s" % (
                self.cfg.ssh_user, self.cfg.ssh_host, self.cfg.ssh_port, exc)) from exc
        self._client = client

    def close(self) -> None:
        if self._client is not None:
            try:
                self._client.close()
            except Exception:
                pass
            self._client = None

    def run_script(self, script: str, interpreter: str = "python3", timeout: int = 120) -> str:
        if self._client is None:
            raise SSHError("SSH connection is not open")
        b64 = base64.b64encode(script.encode("utf-8")).decode("ascii")
        command = "echo %s | base64 -d | %s -" % (b64, interpreter)
        try:
            _stdin, stdout, stderr = self._client.exec_command(command, timeout=timeout)
            out = stdout.read().decode("utf-8", "replace")
            err = stderr.read().decode("utf-8", "replace")
            code = stdout.channel.recv_exit_status()
        except (paramiko.SSHException, socket.timeout, OSError) as exc:
            raise SSHError("اجرای دستور روی سرور ناموفق بود: %s" % exc) from exc
        if code != 0 and "===JSON===" not in out:
            raise SSHError("اسکریپت روی سرور با کد %s خطا داد: %s" % (code, (err or out).strip()[-300:]))
        return out
