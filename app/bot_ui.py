import html
import json
from datetime import datetime
from zoneinfo import ZoneInfo

from telethon import Button

ACTION_NAMES = {
    "comment_loop": "комментарии по расписанию",
    "comment_once": "один комментарий",
    "send_message": "сообщение в чат",
    "reply_message": "ответ на сообщение",
    "read_messages": "чтение чата",
    "search_messages": "поиск сообщений",
    "list_dialogs": "список чатов",
    "chat_info": "информация о чате",
    "react": "реакция на сообщение",
    "delete_messages": "удаление сообщения",
    "edit_message": "изменение сообщения",
    "forward_messages": "пересылка сообщения",
    "pin_message": "закрепление сообщения",
    "unpin_message": "открепление сообщения",
    "send_poll": "опрос",
    "send_file": "отправка файла",
    "mark_read": "отметить прочитанным",
    "join_chat": "вступление в чат",
    "leave_chat": "выход из чата",
    "ask": "ответ на вопрос",
}

STATUS_NAMES = {
    "active": "активна",
    "paused": "на паузе",
    "done": "выполнена",
    "failed": "остановлена с ошибкой",
    "cancelled": "отменена",
}

HELP = (
    "<b>Я умею всё, что умеет аккаунт в Telegram</b>\n"
    "Пиши обычным текстом, например:\n"
    "• «оставь любой комментарий в <code>https://t.me/channel</code> через 10 часов» — "
    "один запуск, пост выберу сам\n"
    "• «комментируй <code>https://t.me/channel/123</code> каждые 10 минут, 50 раз» — цикл\n"
    "• «пиши в <code>@chatname</code> каждые 5 минут бесконечно» — без ограничений\n"
    "• «отправь в <code>@chatname</code> «всем привет»»\n"
    "• «прочитай последние сообщения <code>@chatname</code>» · «найди в <code>@chat</code> слово X»\n"
    "• «покажи мои чаты» · «что за чат <code>@chatname</code>»\n"
    "• «поставь ❤️ на <code>https://t.me/channel/123</code>» · «удали сообщение …»\n"
    "• «перешли <code>https://t.me/channel/123</code> в <code>@other</code>»\n"
    "• «закрепи/открепи …» · «создай опрос … с вариантами …»\n"
    "• «отправь фото <code>https://…</code> в <code>@chat</code>»\n"
    "• «вступи в <code>@chat</code>» · «выйди из <code>@chat</code>» · «отметь прочитанным …»\n"
    "• «измени сообщение … на …» · «ответь на вопрос …»\n"
    "• просто задай любой вопрос или попроси написать/объяснить/перевести/посоветовать — отвечу как помощник\n"
    "• ответом на отчёт: «каждые 5 минут», «через 2 часа», «отмени», «пауза»\n"
    "• перешли пост и напиши, что с ним сделать\n\n"
    "<b>Команды</b>\n"
    "<code>/list</code> — список задач\n"
    "<code>/status 1</code> — отчёт по задаче\n"
    "<code>/pause 1</code> · <code>/resume 1</code> · <code>/cancel 1</code>\n"
    "<code>/dryrun on|off [id]</code> — холостой режим\n"
    "<code>/notify on|off|errors</code> — уведомления\n"
    "<code>/ping</code> — состояние бота"
)


def esc(value) -> str:
    return html.escape(str(value), quote=False)


def code(value) -> str:
    return f"<code>{esc(value)}</code>"


def link(url: str, text: str | None = None) -> str:
    return f'<a href="{html.escape(str(url), quote=True)}">{esc(text or url)}</a>'


def clip(text: str, limit: int = 4000) -> str:
    """Trim long HTML without leaving an unclosed tag."""
    if len(text) <= limit:
        return text
    cut = text[:limit]
    start = cut.rfind("<")
    if start > cut.rfind(">"):
        cut = cut[:start]
    for tag in ("b", "i", "code", "pre"):
        if cut.count(f"<{tag}>") > cut.count(f"</{tag}>"):
            cut += f"</{tag}>"
    return cut


def split_text(text: str, limit: int = 3800) -> list[str]:
    """Split plain text into Telegram-sized chunks on line boundaries."""
    text = (text or "").strip()
    if not text:
        return []
    chunks, current = [], ""
    for line in text.split("\n"):
        while len(line) > limit:
            if current:
                chunks.append(current)
                current = ""
            chunks.append(line[:limit])
            line = line[limit:]
        if len(current) + len(line) + 1 > limit:
            chunks.append(current)
            current = line
        else:
            current = f"{current}\n{line}" if current else line
    if current:
        chunks.append(current)
    return chunks


def when(ts: float, tz: str) -> str:
    return datetime.fromtimestamp(ts, ZoneInfo(tz)).strftime("%d.%m %H:%M:%S")


def duration(seconds) -> str:
    seconds = max(0, int(seconds or 0))
    if seconds < 60:
        return f"{seconds} с"
    if seconds < 3600:
        minutes, rest = divmod(seconds, 60)
        return f"{minutes} мин" if not rest else f"{minutes} мин {rest} с"
    hours, rest = divmod(seconds, 3600)
    minutes = rest // 60
    return f"{hours} ч {minutes} мин" if minutes else f"{hours} ч"


def runs_label(done: int, max_runs: int) -> str:
    return f"{done} из ∞" if not max_runs else f"{done} из {max_runs}"


def task_line(t: dict, tz: str) -> str:
    target = json.loads(t["target_json"])
    action = ACTION_NAMES.get(t["action"], t["action"])
    status = STATUS_NAMES.get(t["status"], t["status"])
    url = target.get("link") or target.get("media_url")
    lines = [
        f"<b>Задача #{t['id']}</b> · {esc(action)}",
        f"Цель: {link(url)}" if url else "Цель: —",
        f"Статус: <b>{esc(status)}</b> · {runs_label(t['runs_done'], t['max_runs'])}",
    ]
    if t["status"] == "active" and t.get("next_run_at"):
        lines.append(f"Следующий запуск: {esc(when(t['next_run_at'], tz))}")
    return "\n".join(lines)


def task_buttons(task_id: int):
    items = [("⏸", "pause"), ("▶️", "resume"), ("❌", "cancel"), ("ℹ️", "status")]
    return [[Button.inline(icon, f"{cmd}:{task_id}".encode()) for icon, cmd in items]]


def run_report(task, ok, text, error, done, started, tz, dry) -> str:
    icon = "✅" if ok else "⚠️"
    lines = [f"{icon} <b>Задача #{task['id']}</b> · " + ("выполнено" if ok else "ошибка")]
    if dry:
        lines.append("<i>Холостой режим — сообщение не отправлено.</i>")
    lines.append(f"Текст: «{esc(text)}»")
    lines.append(f"Время: {esc(when(started, tz))}")
    lines.append(f"Запусков: {done}" + (" (без ограничений)" if not task["max_runs"]
                                         else f" из {task['max_runs']}"))
    if error:
        lines.append(f"Ошибка: {esc(error)}")
    return "\n".join(lines)
