"""Commands, free text, forwarded posts and buttons."""
import json
import logging
import re
import time

from telethon import events

from app import bot_ui
from app.actions import ActionError
from app.planner import make_plan
from app.tglink import from_forward, parse_ref

log = logging.getLogger(__name__)
NOT_AUTHORIZED = "Аккаунт не авторизован, выполните python -m app.login"


class Handlers:
    def __init__(self, storage, access, llm, actions, settings, authorized):
        self.storage, self.access, self.llm, self.actions = storage, access, llm, actions
        self.settings, self.authorized = settings, authorized
        self.started = time.time()

    def register(self, bot):
        bot.add_event_handler(self.on_message, events.NewMessage(incoming=True))
        bot.add_event_handler(self.on_button, events.CallbackQuery())

    async def command(self, name: str, args: list[str]):
        """Single entry point for slash commands, buttons and LLM task actions.
        Returns a list of (text, buttons)."""
        st, tz = self.storage, self.settings.tz
        if name in ("start", "help"):
            return [(bot_ui.HELP, None)]
        if name == "list":
            tasks = await st.tasks()
            return [(bot_ui.task_line(t, tz), bot_ui.task_buttons(t["id"])) for t in tasks] or [("Задач нет.", None)]
        if name == "ping":
            state = "залогинен" if self.authorized() else "не авторизован"
            text = (f"Аптайм {int(time.time() - self.started)} с\nЮзербот: {state}\n"
                    f"Модель: {self.llm.model}\nАктивных задач: {await st.active_count()}")
            return [(text, None)]
        if name == "notify" and args and args[0] in ("on", "off", "errors"):
            await st.set("notify", {"on": "each", "off": "none", "errors": "errors"}[args[0]])
            return [(f"Отчёты: {args[0]}", None)]
        if name == "dryrun" and args and args[0] in ("on", "off"):
            value = int(args[0] == "on")
            if len(args) == 1:
                await st.set("dry_run", str(value))
                note = " (DRY_RUN=true в .env всё равно действует)" if self.settings.dry_run else ""
                return [(f"Глобальный dry run: {args[0]}{note}", None)]
        task_id = args[-1].lstrip("#") if args else ""
        task = await st.task(int(task_id)) if task_id.isdigit() else None
        if name not in ("status", "cancel", "pause", "resume", "dryrun") or not task:
            return [("Не понял команду или нет такой задачи. /help", None)]
        tid = task["id"]
        if name == "dryrun":
            await st.update(tid, dry_run=int(args[0] == "on"))
        elif name == "status":
            lines = [bot_ui.task_line(task, tz),
                     (f"Интервал {task['interval_seconds']} с ±{task['jitter_seconds']}, "
                      f"dry run: {bool(task['dry_run'])}")]
            lines += [f"{bot_ui.when(r['started_at'], tz)} {'ok' if r['ok'] else 'fail'} {r['text']} {r['error'] or ''}"
                      for r in await st.runs(tid)]
            return [("\n".join(lines), bot_ui.task_buttons(tid))]
        else:
            allowed = {"pause": ("active",), "resume": ("paused", "failed"), "cancel": ("active", "paused", "failed")}
            if task["status"] not in allowed[name]:
                return [(f"#{tid} в статусе {task['status']}, действие невозможно.", None)]
            fields = {"status": {"pause": "paused", "resume": "active", "cancel": "cancelled"}[name]}
            if name == "resume":
                fields.update(failures=0, next_run_at=max(task["next_run_at"], time.time()))
            await st.update(tid, **fields)
        return [(bot_ui.task_line(await st.task(tid), tz), bot_ui.task_buttons(tid))]

    async def _reply(self, event, answers):
        for text, buttons in answers:
            await event.reply(text[:4000], buttons=buttons, link_preview=False, parse_mode=None)

    async def on_button(self, event):
        if not await self.access.allowed(event.sender_id):
            return await event.answer("Это приватный бот", alert=True)
        name, task_id = event.data.decode().split(":", 1)
        await event.answer()
        for text, buttons in await self.command(name, [task_id]):
            await event.respond(text[:4000], buttons=buttons, link_preview=False, parse_mode=None)

    async def on_message(self, event):
        if not event.is_private:
            return
        if not await self.access.allowed(event.sender_id):
            return await event.reply("Это приватный бот.")
        try:
            await self._reply(event, await self.handle(event))
        except Exception as e:
            log.exception("handler failed")
            await event.reply(f"Ошибка: {type(e).__name__}. Подробности в логах.")

    async def handle(self, event):
        message = event.message
        text = (message.raw_text or "").strip()
        if message.fwd_from:
            chat = await message.forward.get_chat() if message.forward else None
            ref = from_forward(message.fwd_from, chat)
            if not ref:
                return [("Не смог определить пост, пришлите ссылку.", None)]
            await self.storage.set("forward", ref.link)
            await self.storage.set(f"msg:{message.id}", ref.link)
            return [(f"Понял, пост {ref.chat}/{ref.post_id}. Что сделать?", None)]
        if text.startswith("/"):
            parts = text[1:].split()
            return await self.command(parts[0].split("@")[0].lower() if parts else "", parts[1:])
        if not text:
            return [("Пришлите текст или пересланный пост.", None)]

        context, link = None, None
        replied = await message.get_reply_message() if message.is_reply else None
        if replied:
            link = await self.storage.get(f"msg:{replied.id}")
            found = re.search(r"#(\d+)", replied.raw_text or "")
            task = await self.storage.task(int(found[1])) if found and not link else None
            if task:
                keys = ("id", "action", "interval_seconds", "max_runs", "runs_done", "status")
                context = {k: task[k] for k in keys} | {"target": json.loads(task["target_json"])["link"]}
        link = link or (None if context else await self.storage.get("forward"))
        ref = parse_ref(link or (context["target"] if context else ""))
        plan, notes = await make_plan(self.llm, text, context, ref)

        if plan.action == "help":
            return await self.command("help", [])
        if plan.action == "noop":
            return [(plan.explanation or "Уточните команду.", None)]
        if plan.action.endswith("_task"):
            tid = plan.target.task_id
            if plan.action != "update_task":
                return await self.command(plan.action.removesuffix("_task"), [str(tid)])
            if not await self.storage.task(tid):
                return [("Нет такой задачи.", None)]
            s = plan.schedule
            fields = {k: v for k, v in (("interval_seconds", s.interval_seconds), ("max_runs", s.max_runs),
                                        ("jitter_seconds", s.jitter_seconds)) if v is not None}
            if s.interval_seconds:
                fields.setdefault("jitter_seconds", min(s.interval_seconds // 5, 300))
                fields["next_run_at"] = time.time() + s.interval_seconds
            if plan.text.fixed:
                fields.update(text_mode="fixed", fixed_text=plan.text.fixed)
            elif plan.text.instruction:
                fields.update(text_mode="generate", instruction=plan.text.instruction)
            if not fields:
                return [("Не понял, что изменить.", None)]
            await self.storage.update(tid, **fields)
            return [("Обновил. " + " ".join(notes), None)] + await self.command("status", [str(tid)])

        if not self.authorized():
            return [(NOT_AUTHORIZED, None)]
        await self.storage.set("forward", "")  # a forwarded target is used once
        if plan.action == "read_messages":
            try:
                lines = await self.actions.read(parse_target(plan.target.chat))
            except (ActionError, ValueError) as e:
                return [(f"Не смог прочитать: {e}", None)]
            return [("\n".join(lines) or "Сообщений нет.", None)]
        s = plan.schedule
        chat = parse_target(plan.target.chat)
        if plan.action.startswith("comment"):
            try:
                await self.actions.discussion(chat, plan.target.post_id, join=True)
            except (ActionError, ValueError) as e:
                return [(f"Не могу комментировать: {e}", None)]
        first = time.time() + s.start_delay_seconds
        tid = await self.storage.add_task(
            action=plan.action,
            target_json=json.dumps({"chat": chat, "post_id": plan.target.post_id,
                                    "link": plan.target.link, "language": plan.text.language or "ru"}),
            text_mode=plan.text.mode, instruction=plan.text.instruction, fixed_text=plan.text.fixed,
            interval_seconds=s.interval_seconds, jitter_seconds=s.jitter_seconds, max_runs=s.max_runs,
            next_run_at=first, dry_run=int(plan.dry_run),
        )
        report = [f"Задача #{tid}: {plan.explanation}", f"Цель: {plan.target.link}",
                  f"Запусков: {s.max_runs}, интервал {s.interval_seconds} с",
                  f"Первый запуск: {bot_ui.when(first, self.settings.tz)}", *notes]
        return [("\n".join(report), bot_ui.task_buttons(tid))]


def parse_target(chat: str):
    return int(chat) if chat.isdigit() else chat
