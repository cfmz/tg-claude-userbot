import asyncio
import logging
import os
import re
import signal

import telethon
from telethon import TelegramClient, functions, types
from telethon.errors import BadRequestError
from telethon.sessions import StringSession

from app import bot_ui, health, state_sync
from app.access import Access
from app.actions import Actions
from app.bot_handlers import Handlers
from app.config import Settings
from app.llm import LLM
from app.logging_setup import mask_phone, setup_logging
from app.scheduler import Scheduler
from app.state_sync import StateSync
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
                                  cfg.llm_api_key, cfg.tg_phone, cfg.state_token], cfg.log_file)
    server = await health.start_server(cfg.port) if cfg.port else None
    sync = StateSync(cfg.db_path, cfg.state_repo, cfg.state_token, interval=cfg.state_sync_interval)
    if cfg.startup_delay > 0:
        # A zero-downtime deploy starts the new instance before stopping the old one.
        # Wait so the userbot session is never used from two machines at once.
        log.info("Startup delay %ss: letting a previous instance finish", cfg.startup_delay)
        await asyncio.sleep(cfg.startup_delay)
    while cfg.github_repo and cfg.state_token and await asyncio.to_thread(
            state_sync.actions_running, cfg.github_repo, cfg.state_token):
        # Only one process may use the userbot session: wait for an Actions run to end,
        # then restore the database it saved on exit.
        log.warning("GitHub Actions run is in progress: waiting before connecting")
        await asyncio.sleep(30)
    if sync.enabled:
        try:
            await sync.pull()
        except Exception as e:
            log.warning("state restore failed: %s", e)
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
    keepalive_url = cfg.keepalive_url or os.environ.get("RENDER_EXTERNAL_URL", "")
    try:
        task = asyncio.create_task(scheduler.run())
        keepalive_task = None
        if keepalive_url:
            keepalive_task = asyncio.create_task(
                health.keepalive(keepalive_url, cfg.keepalive_interval, scheduler.stop))
        sync_task = asyncio.create_task(sync.run()) if sync.enabled else None
        minutes = float(os.environ.get("RUN_MINUTES") or 0)
        if minutes > 0:  # stop a minute before the workflow timeout, while we can exit cleanly
            loop.call_later(max(1.0, minutes * 60 - 60), scheduler.stop.set)
        await scheduler.stop.wait()
        if keepalive_task:
            await keepalive_task  # returns as soon as scheduler.stop is set
        if sync_task:
            sync.stop.set()
            try:
                await asyncio.wait_for(sync_task, 20)
            except (TimeoutError, asyncio.CancelledError):
                sync_task.cancel()
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
    finally:
        await health.close_server(server)
        for closer in (bot.disconnect, user.disconnect if user else None, storage.close):
            if closer is None:
                continue
            try:
                await asyncio.wait_for(closer(), 5)
            except Exception as e:
                log.warning("shutdown: %s", type(e).__name__)
        if sync.enabled:
            try:
                await asyncio.wait_for(sync.push(), 30)
            except Exception as e:
                log.warning("state save failed: %s", e)


def run():
    asyncio.run(main())
