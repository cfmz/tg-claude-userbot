class Access:
    """Only the owner may use the bot. Without OWNER_ID the first private sender is remembered."""

    def __init__(self, storage, owner_id: int | None):
        self.storage = storage
        self.owner_id = owner_id

    async def allowed(self, sender_id: int | None) -> bool:
        if not sender_id:
            return False
        if self.owner_id is None:
            stored = await self.storage.get("owner_id")
            if stored is None:
                await self.storage.set("owner_id", str(sender_id))
                stored = str(sender_id)
            self.owner_id = int(stored)
        return sender_id == self.owner_id
