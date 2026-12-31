"""Everything done on behalf of the user account."""
import asyncio
import logging
import random

from telethon import errors
from telethon.tl.functions.channels import JoinChannelRequest
from telethon.tl.functions.messages import GetDiscussionMessageRequest, SetTypingRequest
from telethon.tl.types import PeerChannel, SendMessageTypingAction

log = logging.getLogger(__name__)


class ActionError(Exception):
    """Permanent error: retrying will not help."""


class NoComments(ActionError):
    pass


class Actions:
    def __init__(self, client, pause=(1.5, 4.0)):
        self.client = client
        self.pause = pause

    async def entity(self, chat):
        if isinstance(chat, str):
            return await self.client.get_input_entity(chat)
        try:
            return await self.client.get_input_entity(PeerChannel(chat))
        except ValueError:
            await self.client.get_dialogs()  # a fresh StringSession has no entity cache
            return await self.client.get_input_entity(PeerChannel(chat))

    async def _join(self, group):
        """Join the discussion group so the userbot is allowed to post there."""
        try:
            await self.client(JoinChannelRequest(group))
        except errors.InviteRequestSentError as e:
            raise ActionError("нужно вступить в группу обсуждения вручную (заявка на вступление)") from e
        except errors.ChannelsTooMuchError as e:
            raise ActionError("слишком много каналов/групп, вступите в группу обсуждения вручную") from e
        except (errors.ChannelPrivateError, errors.ChatAdminRequiredError,
                errors.UserBannedInChannelError) as e:
            raise ActionError("не могу вступить в группу обсуждения: нет доступа") from e
        except errors.RPCError as e:
            raise ActionError(f"не удалось вступить в группу обсуждения: {type(e).__name__}") from e

    async def discussion(self, chat, post_id, join=False):
        """Return (discussion group, thread root message id) for a channel post."""
        channel = await self.entity(chat)
        try:
            res = await self.client(GetDiscussionMessageRequest(peer=channel, msg_id=post_id))
        except errors.MsgIdInvalidError as e:
            raise NoComments("у поста нет комментариев (или пост не найден)") from e
        if not res.messages:
            raise NoComments("у поста нет комментариев")
        root = min(res.messages, key=lambda m: m.id)  # albums return several messages
        group_id = getattr(root.peer_id, "channel_id", None)
        group = next((c for c in res.chats if c.id == group_id), None)
        if group is None:
            raise NoComments("не найдена группа обсуждения")
        if join and getattr(group, "left", False):
            await self._join(group)
        return group, root.id

    async def pick_post(self, chat, limit=15) -> int:
        """Pick a recent channel post that has a comment section."""
        try:
            messages = await self.client.get_messages(await self.entity(chat), limit=limit)
        except errors.RPCError as e:
            raise ActionError(f"не смог прочитать канал: {type(e).__name__}") from e
        for message in messages:
            post_id = getattr(message, "id", None)
            if not post_id:
                continue
            try:
                await self.discussion(chat, post_id, join=False)
            except (ActionError, errors.RPCError):
                continue
            return post_id
        raise ActionError("в канале не нашёл постов с комментариями")

    async def _type(self, peer, top_id=None):
        try:
            await self.client(SetTypingRequest(peer=peer, action=SendMessageTypingAction(), top_msg_id=top_id))
        except Exception as e:  # typing is cosmetic
            log.debug("typing failed: %s", e)
        await asyncio.sleep(random.uniform(*self.pause))

    async def execute(self, action: str, chat, post_id, text: str, dry_run: bool):
        if action.startswith("comment"):
            peer, reply_to = await self.discussion(chat, post_id, join=not dry_run)
            top = reply_to
        else:
            peer, top = await self.entity(chat), None
            reply_to = post_id if action == "reply_message" else None
        if dry_run:
            log.info("[DRY RUN] отправил бы в %s/%s: %s", chat, post_id, text)
            return
        await self._type(peer, top)
        # reply_to=<root id> inside the discussion group is a comment under the post.
        await self.client.send_message(peer, text, reply_to=reply_to)

    async def read(self, chat, limit=5) -> list[str]:
        msgs = await self.client.get_messages(await self.entity(chat), limit=limit)
        return [f"{m.id}: {(m.raw_text or '[медиа]')[:200]}" for m in reversed(msgs)]
