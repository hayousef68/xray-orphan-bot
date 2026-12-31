import logging
import os
import sys
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import bot.main as bot_main
from bot.analysis import analyze, survivor_for
from bot.config import Config

logging.disable(logging.CRITICAL)

PORTS = [1212, 1214, 1216, 1218, 1220, 1222, 1818, 1820, 3131, 6644, 6655, 6678, 6689, 7755, 7760, 7790]
ADMIN = 111


def _node(nid, port, status, agent_status="connected"):
    return {"id": nid, "name": "asli", "address": "5.222.55.163", "port": port,
            "status": status, "agent_status": agent_status, "xray_status": "running",
            "desired_revision": "29", "applied_revision": "29",
            "last_seen_at": "2026-12-31 08:04:35", "created_at": "2026-12-31 06:46:08"}


def _inst(unit, pid, node, agent_established=1):
    app = unit[:-8]
    return {"unit": unit, "active_state": "active", "sub_state": "running",
            "unit_file_state": "enabled", "fragment_path": "/etc/systemd/system/" + unit,
            "app_name": app, "app_dir": "/opt/" + app, "data_dir": "/var/lib/" + app,
            "xray_pids": [pid], "xray_pid": pid, "xray_bin": "/var/lib/%s/xray-core/xray" % app,
            "xray_version": "Xray 26.12.31", "agent_pids": [pid - 100],
            "agent_bin": "/opt/%s/bin/rebecca-node" % app, "control_ports": [port_of(node)],
            "agent_established": agent_established, "public_ports": list(PORTS),
            "loopback_ports": [], "established": 10, "applied_revision": 29,
            "peer_ip": "5.222.55.163", "config_cache_exists": True, "inbounds": [],
            "panel_node": node, "bin_links": ["/usr/local/bin/" + app]}


def port_of(node):
    return node["port"] if node else 0


def incident():
    old = _inst("asli2.service", 3122, _node(19, 62055, "deleted"), agent_established=0)
    new = _inst("asss.service", 5435, _node(24, 62250, "connected"))
    return analyze({"ok": True, "hostname": "srv", "time": "2026-12-31 08:05:00 UTC",
                    "local_ips": ["5.222.55.163"],
                    "panel": {"available": True, "error": None, "node_count": 2},
                    "instances": [old, new]})


class FakeAPI:
    def __init__(self, token=None):
        self.calls = []
        self._mid = 100

    def set_my_commands(self):
        pass

    def send_message(self, chat_id, text, reply_markup=None, disable_preview=True):
        self._mid += 1
        self.calls.append(("send", chat_id, text, reply_markup))
        return {"message_id": self._mid}

    def edit_message_text(self, chat_id, message_id, text, reply_markup=None):
        self.calls.append(("edit", chat_id, message_id, text, reply_markup))
        return {"message_id": message_id}

    def answer_callback_query(self, cq_id, text=None):
        self.calls.append(("answer", cq_id, text))

    def texts(self):
        out = []
        for c in self.calls:
            if c[0] in ("send", "edit"):
                out.append(c[-2] if c[0] == "edit" else c[2])
        return "\n".join(out)


def make_bot():
    cfg = Config(bot_token="1:x", admin_ids=[ADMIN], ssh_host="127.0.0.1", ssh_key="/tmp/k")
    fake = FakeAPI()
    with mock.patch.object(bot_main, "TelegramAPI", lambda token: fake):
        bot = bot_main.Bot(cfg)
    return bot, fake


def msg(chat_id, user_id, text):
    return {"message": {"chat": {"id": chat_id}, "from": {"id": user_id}, "text": text}}


def cb(chat_id, user_id, data):
    return {"callback_query": {"id": "cq1", "from": {"id": user_id}, "data": data,
                               "message": {"chat": {"id": chat_id}, "message_id": 50}}}


class BotFlowTests(unittest.TestCase):
    def test_unauthorized_user_is_rejected(self):
        bot, fake = make_bot()
        with mock.patch.object(bot_main, "run_scan") as rs:
            bot._process(msg(999, 999, "/scan"))
        rs.assert_not_called()
        self.assertIn("خصوصی", fake.texts())

    def test_start_sends_welcome_keyboard(self):
        bot, fake = make_bot()
        bot._process(msg(ADMIN, ADMIN, "/start"))
        kind = fake.calls[0][0]
        self.assertEqual(kind, "send")
        self.assertIn("اسکن", fake.calls[0][2])
        self.assertIsNotNone(fake.calls[0][3])

    def test_scan_then_confirm_deletes_orphan(self):
        bot, fake = make_bot()
        scan_res = incident()
        clean_res = {
            "clean": {"ok": True, "error": None, "backup": "/root/backup-orphan-asli2.service-20261231-080000.tar.gz",
                      "backup_size": 1024, "steps": [{"step": "backup", "ok": True, "detail": "ok"},
                                                     {"step": "verify", "ok": True, "detail": "clean"}]},
            "spec": {"survivor": "asss.service"},
            "verify": incident(),  # instance list unchanged shape; still contains asli2 only in report text
        }
        # make verify clean: only healthy node left
        healthy_only = analyze({"ok": True, "hostname": "srv", "time": "t", "local_ips": [],
                                "panel": {"available": True, "error": None, "node_count": 1},
                                "instances": [_inst("asss.service", 5435, _node(24, 62250, "connected"))]})
        clean_res["verify"] = healthy_only

        with mock.patch.object(bot_main, "run_scan", return_value=scan_res), \
             mock.patch.object(bot_main, "run_cleanup", return_value=clean_res) as rc:
            bot._process(cb(ADMIN, ADMIN, "scan"))
            self.assertIn("asli2.service", fake.texts())
            self.assertIn("یتیم", fake.texts())
            bot._process(cb(ADMIN, ADMIN, "del|asli2.service"))
        rc.assert_called_once()
        args = rc.call_args[0]
        self.assertEqual(args[1]["unit"], "asli2.service")
        self.assertEqual(args[2], "asss.service")
        final = fake.calls[-1]
        self.assertEqual(final[0], "edit")
        self.assertIn("backup-orphan-asli2.service", final[3])
        self.assertIn("نود یتیم حذف شد", final[3])

    def test_delete_without_pending_scan_is_refused(self):
        bot, fake = make_bot()
        with mock.patch.object(bot_main, "run_scan") as rs, mock.patch.object(bot_main, "run_cleanup") as rc:
            bot._process(cb(ADMIN, ADMIN, "del|asli2.service"))
        rs.assert_not_called()
        rc.assert_not_called()
        self.assertIn("منقضی", fake.texts())

    def test_delete_aborts_when_state_changed(self):
        bot, fake = make_bot()
        bot.pending[ADMIN] = {"scan": incident(), "ts": time.time()}
        healthy_only = analyze({"ok": True, "hostname": "srv", "time": "t", "local_ips": [],
                                "panel": {"available": True, "error": None, "node_count": 1},
                                "instances": [_inst("asss.service", 5435, _node(24, 62250, "connected"))]})
        with mock.patch.object(bot_main, "run_scan", return_value=healthy_only), \
             mock.patch.object(bot_main, "run_cleanup") as rc:
            bot._process(cb(ADMIN, ADMIN, "del|asli2.service"))
        rc.assert_not_called()
        self.assertIn("وضعیت عوض شده", fake.texts())

    def test_scan_error_is_reported(self):
        bot, fake = make_bot()
        with mock.patch.object(bot_main, "run_scan", side_effect=RuntimeError("ssh down")):
            bot._process(msg(ADMIN, ADMIN, "/scan"))
        self.assertIn("اسکن ناموفق بود", fake.texts())
        self.assertIn("ssh down", fake.texts())

    def test_cancel_clears_pending(self):
        bot, fake = make_bot()
        bot.pending[ADMIN] = {"scan": incident(), "ts": time.time()}
        bot._process(cb(ADMIN, ADMIN, "cancel"))
        self.assertNotIn(ADMIN, bot.pending)
        self.assertIn("لغو شد", fake.texts())


if __name__ == "__main__":
    unittest.main(verbosity=2)
