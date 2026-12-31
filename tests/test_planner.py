import asyncio

from app.planner import make_plan


class FakeLLM:
    def __init__(self, raw):
        self.raw = raw

    async def json(self, system, user):
        return self.raw


def plan(raw, text):
    return asyncio.run(make_plan(FakeLLM(raw), text))[0]


LOOP = '{"action":"comment_loop","target":{"post_id":999},"text":{"instruction":"3 слова"}}'


def test_broken_json():
    assert plan("{oops", "привет").action == "noop"


def test_no_target_and_no_invented_post():
    assert plan(LOOP, "комментируй").action == "noop"
    assert plan(LOOP, "комментируй @chan").action == "noop"


def test_defaults():
    p = plan("Вот: " + LOOP, "комментируй t.me/chan/5")
    assert (p.target.post_id, p.schedule.max_runs, p.schedule.jitter_seconds) == (5, 100, 120)
