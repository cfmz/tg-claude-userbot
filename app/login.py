"""Interactive login: prints TG_SESSION and OWNER_ID. Keep the session secret."""
import asyncio
import os
from getpass import getpass

from telethon import TelegramClient
from telethon.sessions import StringSession


async def main():
    api_id = int(os.getenv("TG_API_ID") or input("api_id: "))
    api_hash = os.getenv("TG_API_HASH") or getpass("api_hash: ")
    client = TelegramClient(StringSession(), api_id, api_hash)
    await client.start(phone=lambda: os.getenv("TG_PHONE") or input("Телефон: "))
    me = await client.get_me()
    print(f"\nTG_SESSION={client.session.save()}\nOWNER_ID={me.id}")
    await client.disconnect()


asyncio.run(main())
