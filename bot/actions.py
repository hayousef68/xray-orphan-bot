"""High level operations used by the Telegram bot: scan and cleanup."""

from __future__ import annotations

import json
import time

from .analysis import analyze, build_clean_spec, survivor_for
from .config import Config
from .remote_scripts import CLEAN_SCRIPT, SCAN_SCRIPT
from .ssh_client import SSHTarget, parse_json_output


def run_scan(cfg: Config, target: SSHTarget | None = None) -> dict:
    """Run the read-only scan and return the annotated result."""
    if target is not None:
        out = target.run_script(SCAN_SCRIPT, interpreter="python3", timeout=90)
    else:
        with SSHTarget(cfg) as t:
            out = t.run_script(SCAN_SCRIPT, interpreter="python3", timeout=90)
    raw = parse_json_output(out)
    if not raw.get("ok"):
        raise RuntimeError("remote scan failed: %s" % raw.get("error"))
    return analyze(raw)


def run_cleanup(cfg: Config, inst: dict, survivor: str) -> dict:
    """Back up, stop, disable and delete one orphan instance.

    Returns {"clean": <script result>, "verify": <fresh scan>}.
    """
    stamp = time.strftime("%Y%m%d-%H%M%S", time.gmtime())
    safe_name = "".join(ch if ch.isalnum() or ch in "-_." else "_" for ch in inst["unit"])
    backup_path = "/root/backup-orphan-%s-%s.tar.gz" % (safe_name, stamp)
    spec = build_clean_spec(inst, survivor, backup_path)
    script = CLEAN_SCRIPT.replace("__SPEC__", repr(json.dumps(spec)))
    with SSHTarget(cfg) as t:
        out = t.run_script(script, interpreter="python3", timeout=300)
        clean = parse_json_output(out)
        verify = run_scan(cfg, target=t)
    return {"clean": clean, "verify": verify, "spec": spec}
