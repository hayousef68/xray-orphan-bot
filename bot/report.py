"""Persian report formatting and inline keyboards for Telegram."""

from __future__ import annotations

import html

VERDICT_LABEL = {
    "orphan": "🔴 یتیم",
    "healthy": "🟢 سالم",
    "suspect": "🟡 مشکوک",
    "conflict": "🟠 تداخل",
    "unknown": "⚪ نامشخص",
}

VERDICT_EMOJI = {
    "orphan": "🔴",
    "healthy": "🟢",
    "suspect": "🟡",
    "conflict": "🟠",
    "unknown": "⚪",
}

STEP_LABEL = {
    "precheck_ports": "بررسی اولیهٔ پورت‌ها",
    "backup": "بکاپ‌گیری",
    "stop": "توقف سرویس",
    "disable": "غیرفعال‌سازی سرویس",
    "postcheck_ports": "بررسی پورت‌ها بعد از توقف",
    "remove": "حذف فایل‌ها",
    "daemon_reload": "بارگذاری مجدد systemd",
    "verify": "تأیید نهایی",
}


def esc(value) -> str:
    return html.escape("" if value is None else str(value), quote=False)


def fmt_ports(ports, limit: int = 8) -> str:
    ports = [int(p) for p in (ports or [])]
    if not ports:
        return "—"
    shown = ", ".join(str(p) for p in ports[:limit])
    if len(ports) > limit:
        shown += " … (+%d)" % (len(ports) - limit)
    return shown


def fmt_size(num: int) -> str:
    size = float(num or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return ("%d %s" % (size, unit)) if unit == "B" else ("%.1f %s" % (size, unit))
        size /= 1024.0
    return "%d B" % (num or 0)


def main_keyboard() -> dict:
    return {"inline_keyboard": [
        [{"text": "🔍 اسکن سرور", "callback_data": "scan"},
         {"text": "📊 وضعیت", "callback_data": "status"}],
        [{"text": "ℹ️ راهنما", "callback_data": "help"}],
    ]}


def scan_keyboard(result: dict) -> dict:
    rows = []
    for unit in (result.get("orphans") or [])[:4]:
        rows.append([{"text": "🗑 حذف %s" % unit, "callback_data": "del|" + unit}])
    rows.append([{"text": "🔄 اسکن مجدد", "callback_data": "scan"},
                 {"text": "❌ بستن", "callback_data": "cancel"}])
    return {"inline_keyboard": rows}


def cancel_keyboard() -> dict:
    return {"inline_keyboard": [[{"text": "🔄 اسکن مجدد", "callback_data": "scan"},
                                 {"text": "❌ بستن", "callback_data": "cancel"}]]}


def format_node_line(inst: dict) -> str:
    node = inst.get("panel_node")
    if not node:
        return "در پنل پیدا نشد"
    status = node.get("status") or "?"
    parts = [
        "id=%s" % node.get("id"),
        "نام: %s" % node.get("name"),
        "وضعیت: %s" % status,
        "agent: %s" % (node.get("agent_status") or "?"),
        "xray: %s" % (node.get("xray_status") or "?"),
    ]
    if node.get("last_seen_at"):
        parts.append("آخرین ارتباط: %s" % node.get("last_seen_at"))
    return " · ".join(parts)


def format_instance(idx: int, inst: dict) -> str:
    verdict = inst.get("verdict") or "unknown"
    lines = []
    lines.append("%s <b>%s</b> — %s" % (VERDICT_EMOJI.get(verdict, "⚪"), esc(inst.get("unit")), VERDICT_LABEL.get(verdict, verdict)))
    lines.append("   PID: <code>%s</code> · %s" % (esc(",".join(str(p) for p in inst.get("xray_pids") or [inst.get("xray_pid")])), esc(inst.get("xray_version") or "نسخه نامشخص")))
    lines.append("   پورت‌های عمومی: %s" % esc(fmt_ports(inst.get("public_ports"))))
    shared = inst.get("shared_ports") or []
    if shared:
        sibs = ", ".join(inst.get("healthy_siblings") or inst.get("sibling_units") or [])
        lines.append("   پورت مشترک: %d (%s)" % (len(shared), esc(fmt_ports(shared, 6))))
        if sibs:
            lines.append("   نود سالم روی همین پورت‌ها: <code>%s</code>" % esc(sibs))
    lines.append("   اتصال زندهٔ ایجنت به پنل: %s" % esc(inst.get("agent_established", 0)))
    lines.append("   وضعیت در پنل: %s" % esc(format_node_line(inst)))
    lines.append("   داده: <code>%s</code> · revision: %s" % (esc(inst.get("data_dir")), esc(inst.get("applied_revision"))))
    lines.append("   دلیل: %s" % esc(inst.get("reason")))
    return "\n".join(lines)


def format_scan(result: dict, compact: bool = False) -> str:
    instances = result.get("instances") or []
    panel_ok = result.get("panel_available")
    lines = []
    lines.append("🔍 <b>%s</b>" % ("وضعیت سرور" if compact else "نتیجهٔ اسکن سرور"))
    host = result.get("hostname") or "?"
    lines.append("🖥 <code>%s</code> · %s" % (esc(host), esc(result.get("time") or "")))
    if panel_ok:
        lines.append("🗄 پنل: ✅ متصل به پایگاه‌داده")
    else:
        lines.append("🗄 پنل: ❌ %s" % esc(result.get("panel_error") or "در دسترس نیست"))
    lines.append("")
    lines.append("<b>نمونه‌های Xray در حال اجرا: %d</b>" % len(instances))
    lines.append("")
    if not instances:
        lines.append("هیچ پردازش Xray در حال اجرایی پیدا نشد.")
    for idx, inst in enumerate(instances, 1):
        lines.append(format_instance(idx, inst))
        if not compact and inst.get("inbounds"):
            tags = []
            for inb in inst["inbounds"][:6]:
                tags.append("%s:%s" % (inb.get("port"), inb.get("tag") or inb.get("protocol") or "?"))
            more = len(inst["inbounds"]) - 6
            txt = "   اینباندها: " + esc(" | ".join(tags))
            if more > 0:
                txt += " … (+%d)" % more
            lines.append(txt)
        lines.append("")
    orphans = result.get("orphans") or []
    if orphans:
        lines.append("⚠️ <b>%d نود یتیم پیدا شد:</b> %s" % (len(orphans), esc(", ".join(orphans))))
        lines.append("برای حذف، دکمهٔ 🗑 را بزن؛ قبل از هر تغییری بکاپ گرفته می‌شود و بعد از تأیید تو حذف انجام می‌شود.")
    else:
        lines.append("✅ <b>هیچ نود یتیمی پیدا نشد.</b>")
    for unit in result.get("conflicts") or []:
        lines.append("🟠 تداخل: <code>%s</code> با نود دیگر روی پورت مشترک است؛ دستی بررسی کن." % esc(unit))
    for unit in result.get("suspects") or []:
        lines.append("🟡 مشکوک: <code>%s</code> (خودکار حذف نمی‌شود)" % esc(unit))
    text = "\n".join(lines)
    if len(text) > 3900:
        text = text[:3880] + "\n… (خلاصه شد)"
    return text


def format_clean_result(result: dict, unit: str) -> str:
    clean = result.get("clean") or {}
    verify = result.get("verify") or {}
    spec = result.get("spec") or {}
    lines = []
    ok = bool(clean.get("ok"))
    lines.append("%s <b>حذف نود یتیم <code>%s</code></b>" % ("✅" if ok else "❌", esc(unit)))
    lines.append("")
    lines.append("<b>مراحل اجرا:</b>")
    for st in clean.get("steps") or []:
        mark = "✅" if st.get("ok") else "❌"
        label = STEP_LABEL.get(st.get("step"), st.get("step"))
        detail = st.get("detail") or ""
        lines.append("%s %s%s" % (mark, esc(label), (" — " + esc(detail[:180])) if detail else ""))
    if clean.get("error"):
        lines.append("")
        lines.append("⛔ خطا: %s" % esc(clean.get("error")))
    backup = clean.get("backup")
    if backup:
        lines.append("")
        lines.append("💾 بکاپ: <code>%s</code> (%s)" % (esc(backup), esc(fmt_size(clean.get("backup_size") or 0))))
        lines.append("برای بازگردانی: <code>tar xzf %s -C / &amp;&amp; systemctl daemon-reload &amp;&amp; systemctl enable --now %s</code>" % (esc(backup), esc(unit)))
    lines.append("")
    lines.append("<b>وضعیت بعد از حذف:</b>")
    survivors = [i for i in verify.get("instances") or [] if i.get("unit") != unit]
    if verify.get("instances"):
        lines.append("نمونه‌های Xray باقی‌مانده: %d" % len(verify["instances"]))
        for inst in verify["instances"]:
            lines.append("%s <b>%s</b> — %s · پورت‌ها: %s" % (
                VERDICT_EMOJI.get(inst.get("verdict"), "⚪"),
                esc(inst.get("unit")),
                VERDICT_LABEL.get(inst.get("verdict"), inst.get("verdict")),
                esc(fmt_ports(inst.get("public_ports"), 6)),
            ))
    else:
        lines.append("⚠️ هیچ Xray دیگری پیدا نشد!")
    still = [u for u in (verify.get("orphans") or []) if u == unit]
    if still:
        lines.append("⚠️ نود یتیم هنوز در اسکن دیده می‌شود؛ دوباره بررسی کن.")
    else:
        lines.append("✅ نود یتیم حذف شد و دیگر در لیست نیست.")
    if spec.get("survivor"):
        lines.append("نود جایگزین: <code>%s</code>" % esc(spec.get("survivor")))
    text = "\n".join(lines)
    if len(text) > 3900:
        text = text[:3880] + "\n… (خلاصه شد)"
    return text


HELP_TEXT = (
    "🤖 <b>ربات حذف Xray یتیم</b>\n\n"
    "این ربات از طریق SSH سرور را اسکن می‌کند و نودهای Xray یتیم را پیدا می‌کند:\n"
    "• نمونه‌های در حال اجرای Xray و پورت‌هایشان\n"
    "• سرویس systemd و دایرکتوری دادهٔ هر نمونه\n"
    "• وضعیت هر نود در پایگاه‌دادهٔ پنل Rebecca\n\n"
    "<b>نود یتیم چیست؟</b> نمونه‌ای که در پنل حذف شده (یا ثبت نشده)، ولی سرویسش هنوز فعال است و پورت‌هایش را با یک نود سالم شریک است؛ در نتیجه بخشی از کانکشن‌ها اشتباهی به آن می‌روند.\n\n"
    "<b>دستورها:</b>\n"
    "/scan — اسکن سرور\n"
    "/status — خلاصهٔ وضعیت\n"
    "/help — همین راهنما\n\n"
    "حذف فقط بعد از تأیید تو انجام می‌شود: اول بکاپ گرفته می‌شود، بعد سرویس stop/disable و فایل‌ها حذف می‌شوند و در پایان دوباره اسکن و تأیید می‌شود.\n"
    "⚠️ اگر پنل در دسترس نباشد یا نود «مشکوک/تداخل» باشد، ربات هیچ چیزی را خودکار حذف نمی‌کند."
)
