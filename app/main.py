import asyncio
import logging
import os
import re
import signal

import telethon
from telethon import TelegramClient, functions, types
from telethon.errors import BadRequestError
from telethon.sessions import StringSession

from app import bot_ui
from app.access import Access
from app.actions import Actions
from app.bot_handlers import Handlers
from app.config import Settings
from app.llm import LLM
from app.logging_setup import mask_phone, setup_logging
from app.scheduler import Scheduler
from app.storage import Storage

log = logging.getLogger("app")
COMMANDS = ["help", "list", "status", "cancel", "pause", "resume", "dryrun", "ping"]


async def connect_user(cfg):
    if not cfg.tg_session:
        return None
    client = None
    try:
        client = TelegramClient(StringSession(cfg.tg_session), cfg.tg_api_id, cfg.tg_api_hash,
                                flood_sleep_threshold=0)
        await client.connect()
        if await client.is_user_authorized():
            return client
        await client.disconnect()
    except Exception as e:
        log.error("Userbot failed to start: %s", type(e).__name__)
        if client:
            await client.disconnect()
    return None


async def main():
    cfg = Settings()
    setup_logging(cfg.log_level, [cfg.tg_bot_token, cfg.tg_api_hash, cfg.tg_session,
                                  cfg.llm_api_key, cfg.tg_phone], cfg.log_file)
    storage = await Storage(cfg.db_path).open()
    llm = LLM(cfg.llm_base_url, cfg.llm_api_key, cfg.llm_model)
    try:
        await llm.pick_model()
    except Exception as e:
        log.error("Cannot list models: %s", type(e).__name__)
    bot = TelegramClient(StringSession(), cfg.tg_api_id, cfg.tg_api_hash)
    await bot.start(bot_token=cfg.tg_bot_token)
    user = await connect_user(cfg)
    access = Access(storage, cfg.owner_id)
    actions = Actions(user)

    async def notify(text, error=False):
        mode = await storage.get("notify") or cfg.notify
        owner = access.owner_id or int(await storage.get("owner_id") or 0)
        if owner and mode != "none" and (error or mode == "each"):
            try:
                await bot.send_message(owner, bot_ui.clip(text), link_preview=False, parse_mode="html")
            except BadRequestError:
                await bot.send_message(owner, re.sub(r"<[^>]+>", "", text)[:4000],
                                       link_preview=False, parse_mode=None)
            except Exception as e:
                log.warning("notify failed: %s", e)

    def authorized():
        return user is not None

    Handlers(storage, access, llm, actions, cfg, authorized).register(bot)
    await bot(functions.bots.SetBotCommandsRequest(
        scope=types.BotCommandScopeDefault(), lang_code="",
        commands=[types.BotCommand(c, f"/{c}") for c in COMMANDS]))
    me = await bot.get_me()
    log.info("Telethon %s, model %s, owner %s, phone %s", telethon.__version__, llm.model,
             cfg.owner_id, mask_phone(cfg.tg_phone))
    log.info("Bot: id=%s @%s", me.id, me.username)
    if user:
        um = await user.get_me()
        log.info("Userbot: id=%s @%s", um.id, um.username)
    else:
        log.warning("Userbot is not authorized: run python -m app.login")

    scheduler = Scheduler(storage, actions, llm, notify, cfg, authorized)
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            loop.add_signal_handler(sig, scheduler.stop.set)
        except NotImplementedError:  # Windows: only signal.signal is available
            signal.signal(sig, lambda *_: loop.call_soon_threadsafe(scheduler.stop.set))
    try:
        task = asyncio.create_task(scheduler.run())
        minutes = float(os.environ.get("RUN_MINUTES") or 0)
        if minutes > 0:  # stop a minute before the workflow timeout, while we can exit cleanly
            loop.call_later(max(1.0, minutes * 60 - 60), scheduler.stop.set)
        await scheduler.stop.wait()
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
    finally:
        for closer in (bot.disconnect, user.disconnect if user else None, storage.close):
            if closer is None:
                continue
            try:
                await asyncio.wait_for(closer(), 5)
            except Exception as e:
                log.warning("shutdown: %s", type(e).__name__)


def run():
    asyncio.run(main())
