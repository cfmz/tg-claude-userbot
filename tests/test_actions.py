import asyncio
from types import SimpleNamespace as NS

from telethon.tl.functions.channels import JoinChannelRequest

from app.actions import Actions


class FakeClient:
    def __init__(self, left):
        self.left = left
        self.calls = []

    async def get_input_entity(self, peer):
        return peer

    async def __call__(self, request):
        self.calls.append(type(request).__name__)
        if isinstance(request, JoinChannelRequest):
            return NS()
        group = NS(id=5, left=self.left)
        root = NS(id=77, peer_id=NS(channel_id=5))
        return NS(messages=[root], chats=[group])

    async def get_messages(self, peer, limit=15):
        self.calls.append("get_messages")
        return [NS(id=70), NS(id=77)]


def test_pick_post_returns_recent_post_with_comments():
    async def go():
        client = FakeClient(left=False)
        post = await Actions(client, pause=(0, 0)).pick_post("@c")
        assert post == 70
        assert client.calls == ["get_messages", "GetDiscussionMessageRequest"]

    asyncio.run(go())


def test_joins_discussion_group_when_not_member():
    async def go():
        client = FakeClient(left=True)
        group, root = await Actions(client, pause=(0, 0)).discussion("@c", 1, join=True)
        assert group.id == 5 and root == 77
        assert client.calls == ["GetDiscussionMessageRequest", "JoinChannelRequest"]

    asyncio.run(go())


def test_no_join_when_member_or_not_requested():
    async def go():
        client = FakeClient(left=False)
        await Actions(client, pause=(0, 0)).discussion("@c", 1, join=True)
        assert client.calls == ["GetDiscussionMessageRequest"]
        client2 = FakeClient(left=True)
        await Actions(client2, pause=(0, 0)).discussion("@c", 1, join=False)
        assert client2.calls == ["GetDiscussionMessageRequest"]

    asyncio.run(go())
