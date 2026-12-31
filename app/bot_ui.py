import json
from datetime import datetime
from zoneinfo import ZoneInfo

from telethon import Button

HELP = """Пишите обычным текстом, например:
• напиши 3 любых слова в комментарии под https://t.me/channel/123 через 5 минут, каждые 10 минут, всего 50 раз
• отправь в @chatname «всем привет»
• прочитай последние сообщения @chatname
Команды: /list /status /cancel /pause /resume /dryrun on|off [id] /notify on|off|errors /ping"""


def when(ts: float, tz: str) -> str:
    return datetime.fromtimestamp(ts, ZoneInfo(tz)).strftime("%d.%m %H:%M:%S")


def task_line(t: dict, tz: str) -> str:
    target = json.loads(t["target_json"])
    line = f"#{t['id']} {t['action']} → {target['link']}\n{t['status']}, {t['runs_done']}/{t['max_runs']}"
    if t["status"] == "active":
        line += f", следующий {when(t['next_run_at'], tz)}"
    return line


def task_buttons(task_id: int):
    items = [("⏸", "pause"), ("▶️", "resume"), ("❌", "cancel"), ("ℹ️", "status")]
    return [[Button.inline(icon, f"{cmd}:{task_id}".encode()) for icon, cmd in items]]


def run_report(task, ok, text, error, done, started, tz, dry) -> str:
    mark = "✅" if ok else "❌"
    line = f"{mark} #{task['id']} {'[DRY RUN] ' if dry else ''}«{text}» {when(started, tz)}"
    line += f", осталось {task['max_runs'] - done} из {task['max_runs']}"
    return line + (f" — {error}" if error else "")
