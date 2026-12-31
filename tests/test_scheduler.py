import asyncio
import json
from types import SimpleNamespace as NS

from app.actions import Actions
from app.scheduler import Scheduler, next_run
from app.storage import Storage


class FakeClient:
    def __init__(self):
        self.sent = []

    async def get_input_entity(self, peer):
        return peer

    async def __call__(self, request):
        root = NS(id=77, peer_id=NS(channel_id=5))
        return NS(messages=[root], chats=[NS(id=5)])

    async def send_message(self, peer, text, reply_to=None):
        self.sent.append((peer.id, text, reply_to))

    async def get_messages(self, peer, limit=15):
        return [NS(id=70)]


async def setup(max_runs=1):
    st = await Storage(":memory:").open()
    client = FakeClient()
    notes = []

    async def notify(text, error=False):
        notes.append(text)

    cfg = NS(dry_run=False, max_actions_per_hour=30, tz="Europe/Samara")
    sch = Scheduler(st, Actions(client, pause=(0, 0)), None, notify, cfg, clock=lambda: 10_000.0)
    tid = await st.add_task(
        action="comment_loop", target_json=json.dumps({"chat": "@c", "post_id": 1, "link": "x"}),
        text_mode="fixed", fixed_text="привет", interval_seconds=600, jitter_seconds=0,
        max_runs=max_runs, next_run_at=0)
    return st, sch, client, tid


def test_next_run():
    assert next_run(100, 600, 0) == 700
    assert next_run(100, 10, 0) == 110
    assert next_run(100, 0, 0) == 101


def test_comment_goes_to_discussion_and_finishes():
    async def go():
        st, sch, client, tid = await setup()
        await sch.tick()
        await sch.tick()
        assert client.sent == [(5, "привет", 77)]
        assert (await st.task(tid))["status"] == "done"

    asyncio.run(go())


def test_no_catch_up_after_restart():
    async def go():
        st, sch, client, tid = await setup(max_runs=50)
        await sch.tick()
        await sch.tick()
        assert len(client.sent) == 1
        assert (await st.task(tid))["next_run_at"] == 10_600

    asyncio.run(go())


def test_picks_post_at_run_time_when_not_set():
    async def go():
        st = await Storage(":memory:").open()
        client = FakeClient()

        async def notify(text, error=False):
            pass

        cfg = NS(dry_run=False, max_actions_per_hour=30, tz="Europe/Samara")
        sch = Scheduler(st, Actions(client, pause=(0, 0)), None, notify, cfg, clock=lambda: 10_000.0)
        tid = await st.add_task(
            action="comment_once",
            target_json=json.dumps({"chat": "@c", "post_id": None, "link": "https://t.me/c"}),
            text_mode="fixed", fixed_text="привет", interval_seconds=600, jitter_seconds=0,
            max_runs=1, next_run_at=0)
        await sch.tick()
        assert client.sent == [(5, "привет", 77)]
        row = await st.task(tid)
        assert row["status"] == "done" and json.loads(row["target_json"])["post_id"] == 70

    asyncio.run(go())
