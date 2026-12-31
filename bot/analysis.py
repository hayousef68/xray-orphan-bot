"""Pure decision logic: turn a raw scan into per-instance verdicts.

Keeping this module free of SSH/Telegram side effects makes the verdict rules
easy to unit-test against real-world fixtures.

Verdicts
--------
healthy   : registered in the panel (not deleted) and not sharing ports with
            another registered node.
orphan    : NOT registered in the panel (deleted row or no row at all), shares
            at least one public listen port with a healthy registered sibling,
            and is therefore a leftover that still receives traffic.
suspect   : not registered, but has no healthy registered sibling on the same
            ports (or has exclusive ports). Never auto-deleted: removing it
            could take the only listener down.
conflict  : registered and sharing public ports with another registered node.
            Needs a human decision, never auto-deleted.
unknown   : panel database could not be read; nothing is auto-deleted.
"""

from __future__ import annotations


def analyze(scan: dict) -> dict:
    """Annotate instances with verdict/reason and return a summary dict.

    The input dict is mutated in place (instances get ``registered``,
    ``shared_ports``, ``sibling_units``, ``healthy_siblings``, ``verdict`` and
    ``reason`` keys) and returned.
    """
    panel = scan.get("panel") or {}
    panel_ok = bool(panel.get("available"))
    instances = scan.get("instances") or []

    port_owners = {}
    for inst in instances:
        for port in inst.get("public_ports") or []:
            port_owners.setdefault(port, []).append(inst.get("unit"))

    for inst in instances:
        node = inst.get("panel_node")
        registered = bool(node) and node.get("status") != "deleted"
        inst["registered"] = registered
        public = inst.get("public_ports") or []
        inst["shared_ports"] = sorted(p for p in public if len(port_owners.get(p, [])) > 1)
        sibs = [
            o for o in instances
            if o.get("unit") != inst.get("unit")
            and set(o.get("public_ports") or []) & set(public)
        ]
        inst["sibling_units"] = sorted(o["unit"] for o in sibs)

    # Second pass: every instance now has its "registered" flag set.
    for inst in instances:
        inst["healthy_siblings"] = sorted(
            o["unit"] for o in instances
            if o.get("unit") in inst["sibling_units"]
            and o.get("registered")
            and ((o.get("panel_node") or {}).get("agent_status") == "connected")
        )

    for inst in instances:
        node = inst.get("panel_node") or {}
        sibs = [o for o in instances if o.get("unit") in inst["sibling_units"]]

        if not panel_ok:
            inst["verdict"] = "unknown"
            inst["reason"] = "پایگاه‌دادهٔ پنل در دسترس نیست؛ حذف خودکار انجام نمی‌شود"
            continue

        if inst["registered"]:
            if any(o.get("registered") for o in sibs):
                inst["verdict"] = "conflict"
                inst["reason"] = "این نود و نود دیگری هر دو در پنل ثبت‌اند و روی پورت مشترک listen می‌کنند"
            else:
                inst["verdict"] = "healthy"
                inst["reason"] = "در پنل ثبت شده و متصل است"
            continue

        # Not registered in the panel (deleted row or no row at all).
        if not str(inst.get("unit") or "").endswith(".service"):
            inst["verdict"] = "suspect"
            inst["reason"] = "پردازش Xray خارج از systemd اجرا شده؛ حذف خودکار ممکن نیست"
            continue
        if sibs and inst["healthy_siblings"]:
            inst["verdict"] = "orphan"
            if node:
                inst["reason"] = (
                    "در پنل حذف شده (id=%s، نام %s) ولی سرویس هنوز فعال است و %d پورت را با نود سالم شریک است"
                    % (node.get("id"), node.get("name"), len(inst["shared_ports"]))
                )
            else:
                inst["reason"] = (
                    "در پنل ثبت نشده ولی سرویس هنوز فعال است و %d پورت را با نود سالم شریک است"
                    % len(inst["shared_ports"])
                )
        elif sibs:
            inst["verdict"] = "suspect"
            inst["reason"] = "پورت مشترک دارد ولی نود سالمِ متصل در پنل پیدا نشد؛ حذف خودکار انجام نمی‌شود"
        else:
            inst["verdict"] = "suspect"
            inst["reason"] = "در پنل ثبت نشده ولی پورت اختصاصی دارد؛ برای جلوگیری از قطعی خودکار حذف نمی‌شود"

    orphans = [i["unit"] for i in instances if i["verdict"] == "orphan"]
    suspects = [i["unit"] for i in instances if i["verdict"] == "suspect"]
    conflicts = [i["unit"] for i in instances if i["verdict"] == "conflict"]
    healthy = [i["unit"] for i in instances if i["verdict"] == "healthy"]

    result = dict(scan)
    result.update({
        "instances": instances,
        "orphans": orphans,
        "suspects": suspects,
        "conflicts": conflicts,
        "healthy": healthy,
        "panel_available": panel_ok,
        "panel_error": panel.get("error"),
    })
    return result


def survivor_for(inst: dict, instances: list) -> str:
    """Return the unit name that keeps serving the orphan's ports."""
    for sib in inst.get("healthy_siblings") or []:
        if any(o.get("unit") == sib for o in instances):
            return sib
    return ""


def build_clean_spec(inst: dict, survivor: str, backup_path: str) -> dict:
    """Build the JSON spec understood by CLEAN_SCRIPT from one orphan instance."""
    extra = []
    for path in inst.get("bin_links") or []:
        if path and path not in extra:
            extra.append(path)
    return {
        "unit": inst["unit"],
        "survivor": survivor,
        "app_name": inst.get("app_name") or "",
        "app_dir": inst.get("app_dir") or "",
        "data_dir": inst.get("data_dir") or "",
        "unit_file": inst.get("fragment_path") or ("/etc/systemd/system/%s" % inst["unit"]),
        "xray_pids": list(inst.get("xray_pids") or []),
        "ports": sorted(set(inst.get("shared_ports") or []) | set(inst.get("public_ports") or [])),
        "extra_paths": extra,
        "backup_path": backup_path,
    }
