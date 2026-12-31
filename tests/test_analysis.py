import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot.analysis import analyze, build_clean_spec, survivor_for
from bot.config import ConfigError, load_config, parse_env_text
from bot.report import format_clean_result, format_scan, scan_keyboard
from bot.ssh_client import SSHError, parse_json_output

PORTS_16 = [1212, 1214, 1216, 1218, 1220, 1222, 1818, 1820, 3131, 6644, 6655, 6678, 6689, 7755, 7760, 7790]


def inst(unit, ports, pid, node=None, agent_established=1, app=None):
    app = app or unit[:-8]
    return {
        "unit": unit,
        "active_state": "active",
        "sub_state": "running",
        "unit_file_state": "enabled",
        "fragment_path": "/etc/systemd/system/%s" % unit,
        "app_name": app,
        "app_dir": "/opt/%s" % app,
        "data_dir": "/var/lib/%s" % app,
        "xray_pids": [pid],
        "xray_pid": pid,
        "xray_bin": "/var/lib/%s/xray-core/xray" % app,
        "xray_version": "Xray 26.12.31",
        "agent_pids": [pid - 100],
        "agent_bin": "/opt/%s/bin/rebecca-node" % app,
        "control_ports": [62000 + (pid % 1000)],
        "agent_established": agent_established,
        "public_ports": list(ports),
        "loopback_ports": [],
        "established": 100,
        "applied_revision": 29,
        "peer_ip": "5.222.55.163",
        "config_cache_exists": True,
        "inbounds": [{"tag": "Xhttp-7755", "port": 7755, "protocol": "vless",
                      "network": "xhttp", "security": "", "clients": 1342}],
        "panel_node": node,
        "bin_links": ["/usr/local/bin/%s" % app],
    }


def node(nid, name, port, status, agent_status="connected", xray_status="running"):
    return {"id": nid, "name": name, "address": "5.222.55.163", "port": port,
            "status": status, "agent_status": agent_status, "xray_status": xray_status,
            "desired_revision": "29", "applied_revision": "29",
            "last_seen_at": "2026-12-31 08:04:35", "created_at": "2026-12-31 06:46:08"}


def scan(instances, panel_available=True, panel_error=None):
    return {
        "ok": True,
        "hostname": "ubuntu-8gb-hel1-2",
        "time": "2026-12-31 08:05:00 UTC",
        "local_ips": ["5.222.55.163"],
        "panel": {"available": panel_available, "source": "/opt/rebecca/.env",
                  "error": panel_error, "node_count": 2},
        "instances": instances,
    }


def incident_scan():
    """The real incident: deleted node 19 still running beside healthy node 24."""
    old = inst("asli2.service", PORTS_16, 3122,
               node(19, "asli", 62055, "deleted"), agent_established=0)
    new = inst("asss.service", PORTS_16, 5435,
               node(24, "asli", 62250, "connected"), agent_established=1)
    return scan([old, new])


class AnalyzeTests(unittest.TestCase):
    def test_incident_marks_old_deleted_node_as_orphan(self):
        res = analyze(incident_scan())
        self.assertEqual(res["orphans"], ["asli2.service"])
        self.assertEqual(res["healthy"], ["asss.service"])
        self.assertEqual(res["suspects"], [])
        self.assertEqual(res["conflicts"], [])
        old = next(i for i in res["instances"] if i["unit"] == "asli2.service")
        new = next(i for i in res["instances"] if i["unit"] == "asss.service")
        self.assertEqual(old["verdict"], "orphan")
        self.assertFalse(old["registered"])
        self.assertEqual(old["shared_ports"], PORTS_16)
        self.assertEqual(old["healthy_siblings"], ["asss.service"])
        self.assertEqual(new["verdict"], "healthy")
        self.assertEqual(new["shared_ports"], PORTS_16)

    def test_single_healthy_node_has_no_orphans(self):
        res = analyze(scan([inst("asss.service", PORTS_16, 5435, node(24, "asli", 62250, "connected"))]))
        self.assertEqual(res["orphans"], [])
        self.assertEqual(res["healthy"], ["asss.service"])

    def test_panel_unavailable_never_flags_orphan(self):
        old = inst("asli2.service", PORTS_16, 3122, node(19, "asli", 62055, "deleted"))
        new = inst("asss.service", PORTS_16, 5435, node(24, "asli", 62250, "connected"))
        res = analyze(scan([old, new], panel_available=False, panel_error="mysql error: access denied"))
        self.assertEqual(res["orphans"], [])
        self.assertTrue(all(i["verdict"] == "unknown" for i in res["instances"]))
        self.assertIn("پایگاه‌دادهٔ پنل", res["instances"][0]["reason"])

    def test_two_registered_nodes_on_same_ports_are_conflict_not_orphan(self):
        a = inst("one.service", PORTS_16, 1001, node(1, "one", 62001, "connected"))
        b = inst("two.service", PORTS_16, 1002, node(2, "two", 62002, "connected"))
        res = analyze(scan([a, b]))
        self.assertEqual(res["orphans"], [])
        self.assertEqual(sorted(res["conflicts"]), ["one.service", "two.service"])

    def test_deleted_node_with_exclusive_ports_is_suspect(self):
        a = inst("old.service", [1111, 2222], 1001, node(1, "old", 62001, "deleted"))
        b = inst("new.service", PORTS_16, 1002, node(2, "new", 62002, "connected"))
        res = analyze(scan([a, b]))
        self.assertEqual(res["orphans"], [])
        self.assertEqual(res["suspects"], ["old.service"])

    def test_deleted_node_sharing_with_unconnected_sibling_is_suspect(self):
        a = inst("old.service", PORTS_16, 1001, node(1, "old", 62001, "deleted"))
        b = inst("new.service", PORTS_16, 1002, node(2, "new", 62002, "connected", agent_status="disconnected"))
        res = analyze(scan([a, b]))
        self.assertEqual(res["orphans"], [])
        self.assertIn("old.service", res["suspects"])

    def test_manual_xray_outside_systemd_is_never_orphan(self):
        a = inst("manual", PORTS_16, 1001, None)
        b = inst("new.service", PORTS_16, 1002, node(2, "new", 62002, "connected"))
        res = analyze(scan([a, b]))
        self.assertEqual(res["orphans"], [])
        self.assertEqual(res["suspects"], ["manual"])
        self.assertIn("خارج از systemd", next(i for i in res["instances"] if i["unit"] == "manual")["reason"])

    def test_node_missing_from_panel_sharing_ports_is_orphan(self):
        a = inst("ghost.service", PORTS_16, 1001, None)
        b = inst("new.service", PORTS_16, 1002, node(2, "new", 62002, "connected"))
        res = analyze(scan([a, b]))
        self.assertEqual(res["orphans"], ["ghost.service"])
        self.assertIn("در پنل ثبت نشده", next(i for i in res["instances"] if i["unit"] == "ghost.service")["reason"])

    def test_survivor_and_clean_spec(self):
        res = analyze(incident_scan())
        old = next(i for i in res["instances"] if i["unit"] == "asli2.service")
        survivor = survivor_for(old, res["instances"])
        self.assertEqual(survivor, "asss.service")
        spec = build_clean_spec(old, survivor, "/root/backup-orphan-asli2.service-20261231-080000.tar.gz")
        self.assertEqual(spec["unit"], "asli2.service")
        self.assertEqual(spec["survivor"], "asss.service")
        self.assertEqual(spec["app_dir"], "/opt/asli2")
        self.assertEqual(spec["data_dir"], "/var/lib/asli2")
        self.assertEqual(spec["unit_file"], "/etc/systemd/system/asli2.service")
        self.assertEqual(spec["xray_pids"], [3122])
        self.assertEqual(sorted(spec["ports"]), sorted(PORTS_16))
        self.assertEqual(spec["extra_paths"], ["/usr/local/bin/asli2"])
        self.assertEqual(spec["backup_path"], "/root/backup-orphan-asli2.service-20261231-080000.tar.gz")


class ReportTests(unittest.TestCase):
    def test_scan_report_mentions_orphan_and_fits_telegram_limit(self):
        res = analyze(incident_scan())
        text = format_scan(res)
        self.assertIn("asli2.service", text)
        self.assertIn("asss.service", text)
        self.assertIn("یتیم", text)
        self.assertLess(len(text), 4096)
        kb = scan_keyboard(res)
        callbacks = [b["callback_data"] for row in kb["inline_keyboard"] for b in row]
        self.assertIn("del|asli2.service", callbacks)
        self.assertIn("scan", callbacks)

    def test_healthy_report_has_no_delete_button(self):
        res = analyze(scan([inst("asss.service", PORTS_16, 5435, node(24, "asli", 62250, "connected"))]))
        text = format_scan(res)
        self.assertIn("هیچ نود یتیمی پیدا نشد", text)
        callbacks = [b["callback_data"] for row in scan_keyboard(res)["inline_keyboard"] for b in row]
        self.assertFalse(any(c.startswith("del|") for c in callbacks))

    def test_clean_report_contains_steps_backup_and_verification(self):
        result = {
            "clean": {"ok": True, "error": None, "backup": "/root/backup-orphan-asli2.service-20261231-080000.tar.gz",
                      "backup_size": 31457280,
                      "steps": [{"step": "backup", "ok": True, "detail": "30 MB"},
                                {"step": "stop", "ok": True, "detail": "stopped"},
                                {"step": "remove", "ok": True, "detail": "removed: /opt/asli2"}]},
            "spec": {"survivor": "asss.service", "unit": "asli2.service"},
            "verify": analyze(scan([inst("asss.service", PORTS_16, 5435, node(24, "asli", 62250, "connected"))])),
        }
        text = format_clean_result(result, "asli2.service")
        self.assertIn("asli2.service", text)
        self.assertIn("backup-orphan-asli2.service", text)
        self.assertIn("نود یتیم حذف شد", text)
        self.assertIn("asss.service", text)
        self.assertLess(len(text), 4096)

    def test_failed_clean_report_contains_error(self):
        result = {"clean": {"ok": False, "error": "port 7755 is not served by another process",
                            "steps": [], "backup": None, "backup_size": 0},
                  "spec": {}, "verify": {"instances": []}}
        text = format_clean_result(result, "old.service")
        self.assertIn("خطا", text)
        self.assertIn("port 7755", text)


class ConfigTests(unittest.TestCase):
    def test_parse_env_text(self):
        env = parse_env_text("# c\nA=1\nB='x y'\nC=\"q\"\n\nbadline\nD=a=b\n")
        self.assertEqual(env, {"A": "1", "B": "x y", "C": "q", "D": "a=b"})

    def test_load_config_ok_and_defaults(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "config.env")
            with open(p, "w", encoding="utf-8") as fh:
                fh.write("BOT_TOKEN=123:ABC\nADMIN_IDS=111,222\nSSH_KEY=/root/k\n")
            cfg = load_config(p)
            self.assertEqual(cfg.bot_token, "123:ABC")
            self.assertEqual(cfg.admin_ids, [111, 222])
            self.assertEqual(cfg.ssh_host, "127.0.0.1")
            self.assertEqual(cfg.ssh_port, 22)
            self.assertTrue(cfg.uses_key)

    def test_load_config_rejects_missing_token_or_admins(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "config.env")
            with open(p, "w", encoding="utf-8") as fh:
                fh.write("ADMIN_IDS=111\nSSH_KEY=/root/k\n")
            with self.assertRaises(ConfigError):
                load_config(p)
            with open(p, "w", encoding="utf-8") as fh:
                fh.write("BOT_TOKEN=123:ABC\nSSH_KEY=/root/k\n")
            with self.assertRaises(ConfigError):
                load_config(p)
            with open(p, "w", encoding="utf-8") as fh:
                fh.write("BOT_TOKEN=123:ABC\nADMIN_IDS=abc\nSSH_KEY=/root/k\n")
            with self.assertRaises(ConfigError):
                load_config(p)
            with open(p, "w", encoding="utf-8") as fh:
                fh.write("BOT_TOKEN=123:ABC\nADMIN_IDS=111\n")
            with self.assertRaises(ConfigError):
                load_config(p)


class SshOutputTests(unittest.TestCase):
    def test_parse_json_output(self):
        out = "some warning\n===JSON===\n{\"ok\": true, \"n\": 1}\n"
        self.assertEqual(parse_json_output(out), {"ok": True, "n": 1})

    def test_parse_json_output_missing_marker(self):
        with self.assertRaises(SSHError):
            parse_json_output("no marker here")

    def test_parse_json_output_invalid_json(self):
        with self.assertRaises(SSHError):
            parse_json_output("===JSON===\nnot-json")


if __name__ == "__main__":
    unittest.main(verbosity=2)
