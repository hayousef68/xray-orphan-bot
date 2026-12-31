"""Telegram bot entrypoint: long polling + sequential worker."""

from __future__ import annotations

import argparse
import logging
import queue
import sys
import threading
import time

from .actions import run_cleanup, run_scan
from .analysis import survivor_for
from .config import Config, ConfigError, load_config
from .report import (
    HELP_TEXT,
    cancel_keyboard,
    format_clean_result,
    format_scan,
    main_keyboard,
    scan_keyboard,
)
from .telegram_api import TelegramAPI, TelegramError

log = logging.getLogger("xray-orphan-bot")

WELCOME_TEXT = (
    "👋 <b>ربات حذف Xray یتیم</b>\n\n"
    "سلام! برای پیدا کردن نودهای Xray یتیم روی سرور، دکمهٔ «🔍 اسکن سرور» را بزن یا /scan را بفرست.\n"
    "هیچ چیزی بدون تأیید تو حذف نمی‌شود."
)

PENDING_TTL = 900  # seconds a scan stays valid for the delete button


class Bot:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.api = TelegramAPI(cfg.bot_token)
        self.admins = set(cfg.admin_ids)
        self.queue: "queue.Queue[dict]" = queue.Queue()
        self.pending: dict[int, dict] = {}

    # ------------------------------------------------------------------ utils
    def is_admin(self, user_id) -> bool:
        try:
            return int(user_id) in self.admins
        except (TypeError, ValueError):
            return False

    def run(self) -> None:
        self.api.set_my_commands()
        worker = threading.Thread(target=self._worker, name="worker", daemon=True)
        worker.start()
        offset = None
        log.info("bot started (admins=%s, ssh=%s@%s:%s)", self.cfg.admin_ids,
                 self.cfg.ssh_user, self.cfg.ssh_host, self.cfg.ssh_port)
        while True:
            try:
                updates = self.api.get_updates(offset, timeout=50) or []
            except TelegramError as exc:
                log.warning("getUpdates failed: %s", exc)
                time.sleep(3)
                continue
            except Exception:
                log.exception("unexpected error in polling loop")
                time.sleep(3)
                continue
            for upd in updates:
                offset = upd.get("update_id", 0) + 1
                self.queue.put(upd)

    def _worker(self) -> None:
        while True:
            upd = self.queue.get()
            try:
                self._process(upd)
            except Exception:
                log.exception("error while processing update")
            finally:
                self.queue.task_done()

    # --------------------------------------------------------------- dispatch
    def _process(self, upd: dict) -> None:
        if "message" in upd:
            self._on_message(upd["message"])
        elif "callback_query" in upd:
            self._on_callback(upd["callback_query"])

    def _on_message(self, msg: dict) -> None:
        chat_id = (msg.get("chat") or {}).get("id")
        user_id = (msg.get("from") or {}).get("id")
        text = (msg.get("text") or "").strip()
        if chat_id is None:
            return
        if not self.is_admin(user_id):
            log.warning("unauthorized message from user=%s chat=%s", user_id, chat_id)
            self.api.send_message(chat_id, "⛔ این ربات خصوصی است و شما به آن دسترسی ندارید.")
            return
        cmd = text.split()[0].split("@")[0].lower() if text else ""
        if cmd in ("/start", "/menu"):
            self.api.send_message(chat_id, WELCOME_TEXT, main_keyboard())
        elif cmd == "/help":
            self.api.send_message(chat_id, HELP_TEXT, main_keyboard())
        elif cmd == "/scan":
            self.do_scan(chat_id, compact=False)
        elif cmd == "/status":
            self.do_scan(chat_id, compact=True)
        elif cmd == "/cancel":
            self.pending.pop(chat_id, None)
            self.api.send_message(chat_id, "❎ لغو شد. هر زمان خواستی دوباره اسکن کن.", main_keyboard())
        else:
            self.api.send_message(chat_id, "دستور ناشناخته. از /scan یا دکمه‌های زیر استفاده کن.", main_keyboard())

    def _on_callback(self, cq: dict) -> None:
        cq_id = cq.get("id")
        data = cq.get("data") or ""
        msg = cq.get("message") or {}
        chat_id = (msg.get("chat") or {}).get("id")
        user_id = (cq.get("from") or {}).get("id")
        if chat_id is None:
            self.api.answer_callback_query(cq_id)
            return
        if not self.is_admin(user_id):
            log.warning("unauthorized callback from user=%s data=%r", user_id, data)
            self.api.answer_callback_query(cq_id, "⛔ دسترسی ندارید")
            return
        if data == "scan":
            self.api.answer_callback_query(cq_id, "شروع اسکن…")
            self.do_scan(chat_id, compact=False)
        elif data == "status":
            self.api.answer_callback_query(cq_id, "در حال گرفتن وضعیت…")
            self.do_scan(chat_id, compact=True)
        elif data == "help":
            self.api.answer_callback_query(cq_id)
            self.api.send_message(chat_id, HELP_TEXT, main_keyboard())
        elif data == "cancel":
            self.api.answer_callback_query(cq_id, "لغو شد")
            self.pending.pop(chat_id, None)
            if msg.get("message_id"):
                try:
                    self.api.edit_message_text(chat_id, msg["message_id"],
                                               "❎ لغو شد. برای شروع دوباره /scan را بزن.",
                                               main_keyboard())
                except TelegramError:
                    pass
        elif data.startswith("del|"):
            unit = data[4:]
            self.api.answer_callback_query(cq_id, "در حال بررسی…")
            self.do_delete(chat_id, unit)
        else:
            self.api.answer_callback_query(cq_id)

    # ----------------------------------------------------------------- actions
    def do_scan(self, chat_id: int, compact: bool = False) -> None:
        placeholder = self.api.send_message(chat_id, "⏳ در حال اتصال به سرور و اسکن نمونه‌های Xray…")
        msg_id = placeholder.get("message_id")
        try:
            result = run_scan(self.cfg)
        except Exception as exc:
            log.exception("scan failed")
            text = "❌ <b>اسکن ناموفق بود</b>\n<code>%s</code>" % _short(exc)
            self._safe_edit(chat_id, msg_id, text, main_keyboard())
            return
        self.pending[chat_id] = {"scan": result, "ts": time.time()}
        text = format_scan(result, compact=compact)
        keyboard = main_keyboard() if compact else scan_keyboard(result)
        self._safe_edit(chat_id, msg_id, text, keyboard)
        log.info("scan done chat=%s instances=%d orphans=%s", chat_id,
                 len(result.get("instances") or []), result.get("orphans"))

    def do_delete(self, chat_id: int, unit: str) -> None:
        pending = self.pending.get(chat_id)
        if not pending or time.time() - pending.get("ts", 0) > PENDING_TTL:
            self.api.send_message(chat_id, "⌛ نتیجهٔ اسکن منقضی شده؛ اول دوباره /scan بزن.", main_keyboard())
            return
        if unit not in (pending["scan"].get("orphans") or []):
            self.api.send_message(chat_id, "این نود در آخرین اسکن به‌عنوان «یتیم» علامت نخورده بود؛ دوباره /scan بزن.", main_keyboard())
            return

        placeholder = self.api.send_message(
            chat_id, "⏳ در حال بررسی مجدد وضعیت <code>%s</code> و اجرای حذف…" % _short(unit))
        msg_id = placeholder.get("message_id")
        try:
            fresh = run_scan(self.cfg)
            inst = next((i for i in fresh.get("instances") or [] if i.get("unit") == unit), None)
            if inst is None or unit not in (fresh.get("orphans") or []):
                self.pending[chat_id] = {"scan": fresh, "ts": time.time()}
                text = ("⚠️ <b>وضعیت عوض شده است</b>\n"
                        "نود <code>%s</code> دیگر در اسکن جدید «یتیم» نیست؛ حذفی انجام نشد.\n\n" % _short(unit))
                text += format_scan(fresh, compact=True)
                self._safe_edit(chat_id, msg_id, text, scan_keyboard(fresh))
                return
            survivor = survivor_for(inst, fresh.get("instances") or [])
            if not survivor:
                self._safe_edit(chat_id, msg_id,
                                "⛔ نود سالمِ جایگزین پیدا نشد؛ برای جلوگیری از قطعی حذف انجام نشد.", main_keyboard())
                return
            log.info("cleanup start chat=%s unit=%s survivor=%s", chat_id, unit, survivor)
            result = run_cleanup(self.cfg, inst, survivor)
            log.info("cleanup finished unit=%s ok=%s", unit, (result.get("clean") or {}).get("ok"))
        except Exception as exc:
            log.exception("cleanup failed unit=%s", unit)
            self._safe_edit(chat_id, msg_id,
                            "❌ <b>خطا در حذف نود یتیم</b>\n<code>%s</code>" % _short(exc), main_keyboard())
            return

        text = format_clean_result(result, unit)
        self.pending[chat_id] = {"scan": result.get("verify") or {}, "ts": time.time()}
        self._safe_edit(chat_id, msg_id, text, cancel_keyboard())

    def _safe_edit(self, chat_id: int, msg_id, text: str, keyboard: dict | None) -> None:
        try:
            if msg_id:
                self.api.edit_message_text(chat_id, msg_id, text, keyboard)
            else:
                self.api.send_message(chat_id, text, keyboard)
        except TelegramError:
            log.exception("failed to edit/send message")
            try:
                self.api.send_message(chat_id, text, keyboard)
            except TelegramError:
                log.exception("failed to send fallback message")


def _short(value, limit: int = 300) -> str:
    import html
    return html.escape(str(value), quote=False)[:limit]


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Telegram bot that finds and removes orphaned Xray nodes")
    parser.add_argument("--config", default="/etc/xray-orphan-bot/config.env", help="path to config.env")
    parser.add_argument("--verbose", action="store_true", help="debug logging")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    try:
        cfg = load_config(args.config)
    except ConfigError as exc:
        log.error("configuration error: %s", exc)
        return 2
    bot = Bot(cfg)
    try:
        bot.run()
    except KeyboardInterrupt:
        log.info("stopped by signal")
    return 0


if __name__ == "__main__":
    sys.exit(main())
