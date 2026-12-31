import asyncio
import json
import logging
import random
import time

from telethon import errors

from app import bot_ui, textgen
from app.actions import ActionError
from app.bot_ui import run_report
from app.tglink import PostRef

log = logging.getLogger(__name__)


def next_run(now: float, interval: int, jitter: int, rnd=random.uniform) -> float:
    return now + max(60, interval + rnd(-jitter, jitter))


class Scheduler:
    def __init__(self, storage, actions, llm, notify, settings, authorized=lambda: True,
                 clock=time.time, sleep=asyncio.sleep):
        self.storage, self.actions, self.llm, self.notify = storage, actions, llm, notify
        self.settings, self.authorized, self.clock, self.sleep = settings, authorized, clock, sleep
        self.stop = asyncio.Event()

    async def run(self):
        while not self.stop.is_set():
            try:
                await self.tick()
            except Exception:
                log.exception("scheduler tick failed")
            try:
                await asyncio.wait_for(self.stop.wait(), 15)
            except TimeoutError:
                pass

    async def tick(self):
        if not self.authorized():
            return
        for row in await self.storage.due(self.clock()):
            if self.stop.is_set():
                break
            task = await self.storage.task(row["id"])  # may have been paused meanwhile
            if task and task["status"] == "active":
                await self.run_task(task)

    async def _postpone_for_limits(self, task, channel) -> bool:
        now = self.clock()
        hour = await self.storage.sent_since(now - 3600)
        if len(hour) >= self.settings.max_actions_per_hour:
            await self.storage.update(task["id"], next_run_at=hour[0] + 3601)
            return True
        if task["action"].startswith("comment"):
            recent = await self.storage.sent_since(now - 60, channel)
            if recent:
                await self.storage.update(task["id"], next_run_at=recent[-1] + 61)
                return True
        return False

    async def run_task(self, task):
        target = json.loads(task["target_json"])
        channel = str(target["chat"]).lower()
        dry = bool(task["dry_run"]) or self.settings.dry_run or await self.storage.get("dry_run") == "1"
        if not dry and await self._postpone_for_limits(task, channel):
            return
        text = task["pending_text"]
        if not text:
            if task["text_mode"] == "fixed":
                text = task["fixed_text"]
            else:
                used = await self.storage.texts(task["id"])
                text = await textgen.generate(self.llm, task["instruction"], target.get("language", "ru"), used)
        started = self.clock()
        # Claim the slot before sending so a crash cannot cause an immediate duplicate.
        await self.storage.update(
            task["id"], next_run_at=next_run(started, task["interval_seconds"], task["jitter_seconds"])
        )
        if task["action"].startswith("comment") and not target.get("post_id"):
            try:
                target["post_id"] = await self.actions.pick_post(target["chat"])
            except (ActionError, errors.RPCError, ValueError) as e:
                await self._finish(task, started, text, str(e), channel)
                return
            target["link"] = PostRef(target["chat"], target["post_id"]).link
            await self.storage.update(task["id"], target_json=json.dumps(target))
        error = None
        for attempt in range(3):
            try:
                await self.actions.execute(task["action"], target["chat"], target.get("post_id"), text, dry)
                error = None
                break
            except errors.FloodWaitError as e:
                error = f"FloodWait {e.seconds} с"
                if attempt == 2:
                    await self._finish(task, started, text, error, channel, fatal=True)
                    return
                if e.seconds > 120 or self.stop.is_set():
                    failures = task["failures"] + 1
                    if failures >= 3:
                        await self._finish(task, started, text, error, channel, fatal=True)
                        return
                    await self.storage.update(task["id"], pending_text=text, failures=failures,
                                              next_run_at=self.clock() + e.seconds + 2)
                    await self.notify(
                        f"⏳ <b>Задача #{task['id']}</b>: {bot_ui.esc(error)}. Повторю тот же текст.",
                        error=True)
                    return
                await self.sleep(e.seconds + 2)
            except (ActionError, errors.RPCError, ValueError) as e:
                await self._finish(task, started, text, str(e), channel,
                                   fatal=isinstance(e, (ActionError, ValueError, errors.ForbiddenError))
                                   or task["failures"] >= 2)
                return
            except Exception as e:  # network and other transient errors
                await self._finish(task, started, text, str(e), channel, fatal=task["failures"] >= 2)
                return
        await self._finish(task, started, text, error, channel, dry=dry)

    async def _finish(self, task, started, text, error, channel, fatal=False, dry=False):
        ok = error is None
        # A failed attempt does not consume one of max_runs.
        done = task["runs_done"] + (1 if ok else 0)
        status = "failed" if fatal else "done" if done >= task["max_runs"] else "active"
        await self.storage.add_run(task["id"], started, ok, text, error, channel, ok and not dry)
        fields = dict(runs_done=done, status=status, pending_text=None,
                      failures=0 if ok else task["failures"] + 1)
        current = await self.storage.task(task["id"])
        if current["status"] != "active":  # cancelled or paused while sending
            fields["status"] = current["status"]
        await self.storage.update(task["id"], **fields)
        await self.notify(run_report(task, ok, text, error, done, started, self.settings.tz, dry), error=not ok)
        if fields["status"] in ("done", "failed"):
            word = "выполнена" if fields["status"] == "done" else "остановлена с ошибкой"
            await self.notify(f"🏁 <b>Задача #{task['id']}</b> {word}.", error=True)
