"""Tiny Telegram Bot API client (stdlib only, long polling)."""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request


class TelegramError(RuntimeError):
    pass


class TelegramAPI:
    def __init__(self, token: str, api_base: str = "https://api.telegram.org"):
        self.token = token
        self.base = "%s/bot%s" % (api_base.rstrip("/"), token)

    def call(self, method: str, params: dict | None = None, timeout: int = 60, _retries: int = 2):
        url = "%s/%s" % (self.base, method)
        data = json.dumps(params or {}).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
        for attempt in range(_retries + 1):
            try:
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    body = json.loads(resp.read().decode("utf-8", "replace"))
                if body.get("ok"):
                    return body.get("result")
                desc = body.get("description") or "unknown Telegram error"
                if body.get("error_code") == 429 and attempt < _retries:
                    time.sleep(int((body.get("parameters") or {}).get("retry_after", 2)) + 1)
                    continue
                raise TelegramError("%s: %s" % (method, desc))
            except urllib.error.HTTPError as exc:
                raw = ""
                try:
                    raw = exc.read().decode("utf-8", "replace")
                    body = json.loads(raw)
                except Exception:
                    body = {}
                desc = body.get("description") or raw or str(exc)
                if body.get("error_code") == 429 and attempt < _retries:
                    time.sleep(int((body.get("parameters") or {}).get("retry_after", 2)) + 1)
                    continue
                raise TelegramError("%s: HTTP %s %s" % (method, exc.code, desc)) from exc
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                if attempt < _retries:
                    time.sleep(2 + attempt * 2)
                    continue
                raise TelegramError("%s: network error: %s" % (method, exc)) from exc
        raise TelegramError("%s: exhausted retries" % method)

    def get_updates(self, offset: int | None, timeout: int = 50):
        params = {"timeout": timeout, "allowed_updates": ["message", "callback_query"]}
        if offset is not None:
            params["offset"] = offset
        return self.call("getUpdates", params, timeout=timeout + 15)

    def send_message(self, chat_id: int, text: str, reply_markup: dict | None = None, disable_preview: bool = True):
        params = {"chat_id": chat_id, "text": text, "parse_mode": "HTML",
                  "disable_web_page_preview": disable_preview}
        if reply_markup is not None:
            params["reply_markup"] = reply_markup
        return self.call("sendMessage", params, timeout=30)

    def edit_message_text(self, chat_id: int, message_id: int, text: str, reply_markup: dict | None = None):
        params = {"chat_id": chat_id, "message_id": message_id, "text": text,
                  "parse_mode": "HTML", "disable_web_page_preview": True}
        if reply_markup is not None:
            params["reply_markup"] = reply_markup
        try:
            return self.call("editMessageText", params, timeout=30)
        except TelegramError as exc:
            if "message is not modified" in str(exc):
                return None
            raise

    def answer_callback_query(self, callback_query_id: str, text: str | None = None):
        params = {"callback_query_id": callback_query_id}
        if text:
            params["text"] = text
        try:
            return self.call("answerCallbackQuery", params, timeout=15)
        except TelegramError:
            return None

    def set_my_commands(self):
        try:
            self.call("setMyCommands", {"commands": [
                {"command": "scan", "description": "اسکن سرور برای پیدا کردن Xray یتیم"},
                {"command": "status", "description": "خلاصهٔ وضعیت نمونه‌های Xray"},
                {"command": "help", "description": "راهنما"},
            ]}, timeout=15)
        except TelegramError:
            pass
