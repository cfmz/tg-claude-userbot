"""Everything done on behalf of the user account."""
import asyncio
import logging
import random

from telethon import errors
from telethon import utils as tl_utils
from telethon.tl.functions.channels import JoinChannelRequest, LeaveChannelRequest
from telethon.tl.functions.messages import GetDiscussionMessageRequest, SendReactionRequest, SetTypingRequest
from telethon.tl.types import (
    InputMediaPoll,
    PeerChannel,
    PeerChat,
    PeerUser,
    Poll,
    PollAnswer,
    ReactionEmoji,
    SendMessageTypingAction,
    TextWithEntities,
)

log = logging.getLogger(__name__)

SEND_TEXT_ACTIONS = {"send_message", "reply_message", "send_poll", "send_file"}
COMMENT_ACTIONS = {"comment_loop", "comment_once"}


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
        except (ValueError, TypeError):
            pass
        for peer in (PeerUser(chat), PeerChat(chat)):
            try:
                return await self.client.get_input_entity(peer)
            except (ValueError, TypeError):
                continue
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

    def _poll(self, question: str, options: list[str]):
        answers = [PollAnswer(text=TextWithEntities(text=o, entities=[]), option=bytes([i]))
                   for i, o in enumerate(options)]
        poll = Poll(id=0, question=TextWithEntities(text=question, entities=[]),
                    answers=answers, hash=0)
        return InputMediaPoll(poll=poll)

    async def execute(self, action: str, target: dict, text: str, dry_run: bool):
        chat = target.get("chat")
        post_id = target.get("post_id")
        if action in COMMENT_ACTIONS:
            peer, reply_to = await self.discussion(chat, post_id, join=not dry_run)
            top = reply_to
        else:
            peer, top = await self.entity(chat), None
            reply_to = post_id if action == "reply_message" else None
        if dry_run and action in COMMENT_ACTIONS | SEND_TEXT_ACTIONS | {
                "forward_messages", "react", "delete_messages", "edit_message",
                "pin_message", "unpin_message", "mark_read", "join_chat", "leave_chat"}:
            log.info("[DRY RUN] %s в %s/%s: %s", action, chat, post_id, text)
            return
        if action in COMMENT_ACTIONS or action in SEND_TEXT_ACTIONS:
            await self._type(peer, top)
        if action in COMMENT_ACTIONS:
            # reply_to=<root id> inside the discussion group is a comment under the post.
            await self.client.send_message(peer, text, reply_to=reply_to)
        elif action == "send_message":
            await self.client.send_message(peer, text)
        elif action == "reply_message":
            await self.client.send_message(peer, text, reply_to=reply_to)
        elif action == "send_poll":
            options = [str(o) for o in (target.get("options") or ["Да", "Нет"])][:10]
            await self.client.send_file(peer, self._poll(text, options))
        elif action == "send_file":
            url = target.get("media_url")
            if not url:
                raise ActionError("нужна ссылка на файл или фото (media_url)")
            await self.client.send_file(peer, url, caption=text or None)
        elif action == "react":
            emoji = target.get("emoji") or "👍"
            await self.client(SendReactionRequest(peer=peer, msg_id=post_id,
                                                  reaction=[ReactionEmoji(emoticon=emoji)]))
        elif action == "delete_messages":
            await self.client.delete_messages(peer, post_id)
        elif action == "edit_message":
            await self.client.edit_message(peer, post_id, text)
        elif action == "forward_messages":
            to_chat = target.get("to_chat")
            if not to_chat:
                raise ActionError("не указал, куда переслать (to_chat)")
            dest = await self.entity(to_chat)
            await self.client.forward_messages(dest, post_id, from_peer=peer)
        elif action == "pin_message":
            await self.client.pin_message(peer, post_id)
        elif action == "unpin_message":
            await self.client.unpin_message(peer, post_id)
        elif action == "mark_read":
            await self.client.send_read_acknowledge(peer)
        elif action == "join_chat":
            await self._join(tl_utils.get_input_channel(peer) if hasattr(peer, "channel_id") else peer)
        elif action == "leave_chat":
            channel = tl_utils.get_input_channel(peer) if hasattr(peer, "channel_id") else peer
            await self.client(LeaveChannelRequest(channel))
        else:
            raise ActionError(f"не знаю действие {action}")

    async def read(self, chat, limit=5) -> list[str]:
        msgs = await self.client.get_messages(await self.entity(chat), limit=limit)
        return [f"{m.id}: {(m.raw_text or '[медиа]')[:200]}" for m in reversed(msgs)]

    async def search(self, chat, query: str, limit=10) -> list[str]:
        msgs = await self.client.get_messages(await self.entity(chat), limit=limit, search=query)
        return [f"{m.id}: {(m.raw_text or '[медиа]')[:200]}" for m in msgs]

    async def dialogs(self, limit=25) -> list[str]:
        out = []
        async for d in self.client.iter_dialogs(limit=limit):
            ent = getattr(d, "entity", d)
            title = (getattr(ent, "title", None) or getattr(ent, "first_name", None)
                     or str(getattr(ent, "id", "?")))
            uname = getattr(ent, "username", None)
            kind = "канал" if getattr(ent, "broadcast", False) else (
                "группа" if getattr(ent, "megagroup", False) or getattr(ent, "title", None) else "личка")
            tail = f", @{uname}" if uname else ""
            out.append(f"{title} ({kind}, id={getattr(ent, 'id', '?')}{tail})")
        return out

    async def chat_info(self, chat) -> list[str]:
        ent = await self.client.get_entity(chat)
        lines = [f"Название: {getattr(ent, 'title', None) or getattr(ent, 'first_name', None) or '—'}"]
        if getattr(ent, "username", None):
            lines.append(f"Юзернейм: @{ent.username}")
        lines.append(f"ID: {getattr(ent, 'id', '—')}")
        if getattr(ent, "broadcast", False):
            lines.append("Тип: канал")
        elif getattr(ent, "megagroup", False):
            lines.append("Тип: супергруппа")
        if getattr(ent, "about", None):
            lines.append(f"О себе: {ent.about[:200]}")
        if getattr(ent, "participants_count", None):
            lines.append(f"Участников: {ent.participants_count}")
        return lines
