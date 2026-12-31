"""Parsing of Telegram links, mentions and forwarded posts."""
import re
from dataclasses import dataclass


@dataclass(frozen=True)
class PostRef:
    chat: str | int  # "@username" or internal channel id
    post_id: int | None = None

    @property
    def link(self) -> str:
        base = f"c/{self.chat}" if isinstance(self.chat, int) else self.chat.lstrip("@")
        return f"https://t.me/{base}" + (f"/{self.post_id}" if self.post_id else "")

    @property
    def key(self) -> str:
        return str(self.chat).lower()


LINK = re.compile(
    r"(?:https?://)?(?<![\w.])(?:t|telegram)\.me/"
    r"(?:c/(?P<cid>\d+)(?:/\d+(?=/\d))?|(?P<user>[A-Za-z]\w{3,31}))"
    r"(?:/(?P<post>\d+))?(?![\w+])"
)
MENTION = re.compile(r"(?<![\w/.])@([A-Za-z]\w{3,31})(?:\s*(?:/|#|пост|id)\s*(\d+)|\s+(\d+)(?=\s*$))?")


def find_refs(text: str) -> list[PostRef]:
    refs = []
    for m in LINK.finditer(text or ""):
        chat = int(m["cid"]) if m["cid"] else "@" + m["user"]
        refs.append(PostRef(chat, int(m["post"]) if m["post"] else None))
    for m in MENTION.finditer(text or ""):
        post = m[2] or m[3]
        refs.append(PostRef("@" + m[1], int(post) if post else None))
    return refs


def parse_ref(text: str) -> PostRef | None:
    refs = find_refs(text)
    return refs[0] if refs else None


def from_forward(fwd, chat=None) -> PostRef | None:
    """fwd is Message.fwd_from; chat is the resolved source channel, if known."""
    post = getattr(fwd, "channel_post", None)
    cid = getattr(getattr(fwd, "from_id", None), "channel_id", None)
    if not post or not cid:
        return None
    username = getattr(chat, "username", None)
    return PostRef("@" + username if username else cid, post)
