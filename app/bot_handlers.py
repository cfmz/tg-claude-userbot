"""Commands, free text, forwarded posts and buttons."""
import json
import logging
import re
import time

from telethon import events
from telethon.errors import BadRequestError

from app import bot_ui
from app.actions import ActionError
from app.planner import make_plan
from app.tglink import from_forward, parse_ref

log = logging.getLogger(__name__)
NOT_AUTHORIZED = "Аккаунт не авторизован, выполните <code>python -m app.login</code>"
NOTIFY_NAMES = {"on": "включены (каждый запуск)", "off": "выключены", "errors": "только ошибки"}
STATUS_NAMES = {"active": "активна", "paused": "на паузе", "done": "выполнена",
                "failed": "остановлена с ошибкой", "cancelled": "отменена"}


class _Typing:
    """Shows the "typing…" status in a chat while the bot is working."""

    def __init__(self, event):
        self.event, self.cm = event, None

    async def __aenter__(self):
        try:
            self.cm = self.event.client.action(self.event.chat_id, "typing")
            await self.cm.__aenter__()
        except Exception as e:
            log.debug("typing indicator failed: %s", e)
            self.cm = None
        return self

    async def __aexit__(self, *exc):
        if self.cm is not None:
            try:
                await self.cm.__aexit__(*exc)
            except Exception as e:
                log.debug("typing cancel failed: %s", e)
            self.cm = None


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
            text = "\n".join([
                "🟢 <b>Бот на связи</b>",
                f"⏱ Аптайм: {bot_ui.duration(time.time() - self.started)}",
                f"👤 Юзербот: {state}",
                f"🤖 Модель: {bot_ui.code(self.llm.model)}",
                f"📋 Активных задач: {await st.active_count()}",
            ])
            return [(text, None)]
        if name == "notify" and args and args[0] in ("on", "off", "errors"):
            await st.set("notify", {"on": "each", "off": "none", "errors": "errors"}[args[0]])
            return [(f"🔔 Отчёты: <b>{NOTIFY_NAMES[args[0]]}</b>", None)]
        if name == "dryrun" and args and args[0] in ("on", "off"):
            value = int(args[0] == "on")
            if len(args) == 1:
                await st.set("dry_run", str(value))
                note = " (DRY_RUN=true в .env всё равно действует)" if self.settings.dry_run else ""
                return [(f"🧪 Глобальный холостой режим: <b>{'вкл' if value else 'выкл'}</b>{note}", None)]
        task_id = args[-1].lstrip("#") if args else ""
        task = await st.task(int(task_id)) if task_id.isdigit() else None
        if name not in ("status", "cancel", "pause", "resume", "dryrun") or not task:
            return [("Не понял команду или нет такой задачи. /help", None)]
        tid = task["id"]
        if name == "dryrun":
            await st.update(tid, dry_run=int(args[0] == "on"))
        elif name == "status":
            lines = [bot_ui.task_line(task, tz),
                     (f"Интервал: {bot_ui.duration(task['interval_seconds'])} ±{task['jitter_seconds']} с · "
                      f"холостой режим: {'да' if task['dry_run'] else 'нет'}")]
            runs = await st.runs(tid)
            if runs:
                lines.append("<b>Последние запуски</b>")
            for r in runs:
                mark = "✅" if r["ok"] else "⚠️"
                text = f"«{bot_ui.esc(r['text'])}»" if r["text"] else "—"
                tail = f" — {bot_ui.esc(r['error'])}" if r["error"] else ""
                lines.append(f"{mark} {bot_ui.when(r['started_at'], tz)} · {text}{tail}")
            return [("\n".join(lines), bot_ui.task_buttons(tid))]
        else:
            allowed = {"pause": ("active",), "resume": ("paused", "failed"), "cancel": ("active", "paused", "failed")}
            if task["status"] not in allowed[name]:
                status = STATUS_NAMES.get(task["status"], task["status"])
                return [(f"Задача #{tid} в статусе «{status}», действие невозможно.", None)]
            fields = {"status": {"pause": "paused", "resume": "active", "cancel": "cancelled"}[name]}
            if name == "resume":
                fields.update(failures=0, next_run_at=max(task["next_run_at"], time.time()))
            await st.update(tid, **fields)
        return [(bot_ui.task_line(await st.task(tid), tz), bot_ui.task_buttons(tid))]

    async def _send(self, message, text, buttons=None):
        text = bot_ui.clip(text)
        try:
            await message.reply(text, buttons=buttons, link_preview=False, parse_mode="html")
        except BadRequestError:
            plain = re.sub(r"<[^>]+>", "", text)
            await message.reply(plain, buttons=buttons, link_preview=False, parse_mode=None)

    async def _reply(self, event, answers):
        for text, buttons in answers:
            await self._send(event, text, buttons)

    async def on_button(self, event):
        if not await self.access.allowed(event.sender_id):
            return await event.answer("Это приватный бот", alert=True)
        name, task_id = event.data.decode().split(":", 1)
        await event.answer()
        for text, buttons in await self.command(name, [task_id]):
            await self._send(event, text, buttons)

    async def on_message(self, event):
        if not event.is_private:
            return
        if not await self.access.allowed(event.sender_id):
            return await event.reply("Это приватный бот.")
        async with _Typing(event):
            try:
                answers = await self.handle(event)
                await self._reply(event, answers)
                await self._remember(event, answers)
            except Exception as e:
                log.exception("handler failed")
                await event.reply(f"Ошибка: {type(e).__name__}. Подробности в логах.")

    async def _remember(self, event, answers):
        text = (event.message.raw_text or "").strip()
        if not text or text.startswith("/"):
            return
        await self.storage.add_message("user", text[:500])
        reply = "\n".join(re.sub(r"<[^>]+>", "", t) for t, _ in answers).strip()
        if reply:
            await self.storage.add_message("bot", reply[:500])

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
            return [(f"Готово, вижу пост {bot_ui.code(f'{ref.chat}/{ref.post_id}')}. Что сделать?", None)]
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
        history = await self.storage.history()
        plan, notes = await make_plan(self.llm, text, context, ref, history)

        if plan.action == "help":
            return await self.command("help", [])
        if plan.action == "noop":
            return [(bot_ui.esc(plan.explanation or "Уточните команду."), None)]
        if plan.action.endswith("_task"):
            tid = plan.target.task_id
            if plan.action != "update_task":
                return await self.command(plan.action.removesuffix("_task"), [str(tid)])
            if not await self.storage.task(tid):
                return [("Нет такой задачи.", None)]
            s = plan.schedule
            fields = {k: v for k, v in (("interval_seconds", s.interval_seconds), ("max_runs", s.max_runs),
                                        ("jitter_seconds", s.jitter_seconds)) if v is not None}
            if s.start_delay_seconds:
                fields["next_run_at"] = time.time() + s.start_delay_seconds
            elif s.interval_seconds:
                fields.setdefault("jitter_seconds", min(s.interval_seconds // 5, 300))
                fields["next_run_at"] = time.time() + s.interval_seconds
            if plan.text.fixed:
                fields.update(text_mode="fixed", fixed_text=plan.text.fixed)
            elif plan.text.instruction:
                fields.update(text_mode="generate", instruction=plan.text.instruction)
            if not fields:
                return [("Не понял, что изменить.", None)]
            await self.storage.update(tid, **fields)
            header = "✏️ <b>Обновил</b>" + (" " + bot_ui.esc(" ".join(notes)) if notes else "")
            return [(header, None)] + await self.command("status", [str(tid)])

        if not self.authorized():
            return [(NOT_AUTHORIZED, None)]
        await self.storage.set("forward", "")  # a forwarded target is used once
        if plan.action == "read_messages":
            try:
                lines = await self.actions.read(parse_target(plan.target.chat),
                                                limit=plan.target.count or 10)
            except (ActionError, ValueError) as e:
                return [(f"Не смог прочитать: {bot_ui.esc(e)}", None)]
            return [("\n".join(bot_ui.esc(line) for line in lines) or "Сообщений нет.", None)]
        if plan.action == "list_dialogs":
            try:
                lines = await self.actions.dialogs(limit=plan.target.count or 30)
            except Exception as e:
                return [(f"Не смог получить список чатов: {bot_ui.esc(e)}", None)]
            return [("\n".join(bot_ui.esc(line) for line in lines) or "Чатов нет.", None)]
        if plan.action == "search_messages":
            if not plan.target.chat or not plan.target.query:
                return [("Нужен чат и слово для поиска.", None)]
            try:
                lines = await self.actions.search(
                    parse_target(plan.target.chat), plan.target.query, limit=plan.target.count or 20)
            except (ActionError, ValueError) as e:
                return [(f"Не смог искать: {bot_ui.esc(e)}", None)]
            return [("\n".join(bot_ui.esc(line) for line in lines) or "Ничего не нашёл.", None)]
        if plan.action == "chat_info":
            if not plan.target.chat:
                return [("Нужен чат или канал.", None)]
            try:
                lines = await self.actions.chat_info(parse_target(plan.target.chat))
            except (ActionError, ValueError) as e:
                return [(f"Не смог получить информацию: {bot_ui.esc(e)}", None)]
            return [("\n".join(bot_ui.esc(line) for line in lines), None)]
        if plan.action == "ask":
            try:
                answer = await self.llm.answer(
                    plan.text.fixed or plan.text.instruction or text,
                    plan.text.language or "ru", history)
            except Exception as e:
                return [(f"Не смог ответить: {bot_ui.esc(e)}", None)]
            return [(bot_ui.esc(part), None) for part in bot_ui.split_text(answer)] or [
                ("Не смог ответить.", None)]
        s = plan.schedule
        chat = parse_target(plan.target.chat) if plan.target.chat else None
        if plan.action.startswith("comment"):
            if plan.target.post_id:
                try:
                    await self.actions.discussion(chat, plan.target.post_id, join=True)
                except (ActionError, ValueError) as e:
                    return [(f"Не могу комментировать: {bot_ui.esc(e)}", None)]
            else:
                try:
                    await self.actions.entity(chat)
                except ValueError as e:
                    return [(f"Не нашёл канал: {bot_ui.esc(e)}", None)]
        elif chat is not None:
            try:
                await self.actions.entity(chat)
            except Exception as e:
                return [(f"Не нашёл чат: {bot_ui.esc(e)}", None)]
        if plan.action == "send_file" and not plan.target.media_url:
            return [("Нужна ссылка на фото или файл (https://…).", None)]
        if plan.action == "forward_messages" and plan.target.to_chat:
            try:
                await self.actions.entity(parse_target(plan.target.to_chat))
            except Exception as e:
                return [(f"Не нашёл чат для пересылки: {bot_ui.esc(e)}", None)]
        target = {
            "chat": chat,
            "post_id": plan.target.post_id,
            "link": plan.target.link,
            "language": plan.text.language or "ru",
        }
        for key in ("emoji", "to_chat", "options", "media_url", "query"):
            value = getattr(plan.target, key)
            if value:
                target[key] = value
        first = time.time() + s.start_delay_seconds
        tid = await self.storage.add_task(
            action=plan.action,
            target_json=json.dumps(target, ensure_ascii=False),
            text_mode=plan.text.mode, instruction=plan.text.instruction, fixed_text=plan.text.fixed,
            interval_seconds=s.interval_seconds, jitter_seconds=s.jitter_seconds, max_runs=s.max_runs,
            next_run_at=first, dry_run=int(plan.dry_run),
        )
        report = [
            f"✅ <b>Задача #{tid} создана</b>",
            bot_ui.esc(plan.explanation),
            f"Цель: {bot_ui.link(plan.target.link or plan.target.media_url)}"
            if (plan.target.link or plan.target.media_url) else "Цель: —",
            ("Один запуск" if s.max_runs == 1 else
             f"Запусков: <b>{'∞' if not s.max_runs else s.max_runs}</b> · "
             f"интервал: <b>{bot_ui.duration(s.interval_seconds)}</b>"),
            f"Первый запуск: {bot_ui.when(first, self.settings.tz)}",
        ]
        report += [bot_ui.esc(n) for n in notes]
        return [("\n".join(report), bot_ui.task_buttons(tid))]


def parse_target(chat: str):
    return int(chat) if chat.isdigit() else chat
