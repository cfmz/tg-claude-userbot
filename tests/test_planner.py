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
    assert plan(LOOP, "комментируй t.me/chan/5").target.post_id == 5


def test_no_count_means_single_run():
    raw = ('{"action":"comment_loop","target":{},"text":{"instruction":"3 слова"},'
           '"schedule":{"start_delay_seconds":600}}')
    p = plan(raw, "прокомментируй t.me/chan/5 через 10 минут")
    assert (p.action, p.target.post_id) == ("comment_once", 5)
    assert (p.schedule.max_runs, p.schedule.start_delay_seconds) == (1, 600)
    assert p.schedule.jitter_seconds == 120


def test_channel_without_post_is_not_refused():
    p = plan('{"action":"comment_once","target":{}}', "оставь комментарий в t.me/chan")
    assert p.action == "comment_once" and p.target.post_id is None
    assert p.target.link == "https://t.me/chan"


def test_empty_instruction_defaults_to_generated_comment():
    p = plan('{"action":"comment_once","target":{}}', "оставь любой комментарий t.me/chan/5")
    assert p.text.instruction


def test_loop_default_is_unlimited():
    p = plan('{"action":"comment_loop","target":{},"schedule":{"interval_seconds":300}}',
             "комментируй t.me/chan/5 каждые 5 минут")
    assert (p.action, p.schedule.max_runs, p.schedule.interval_seconds) == ("comment_loop", 0, 300)


def test_delay_parsed_as_interval_is_fixed():
    p = plan('{"action":"comment_loop","target":{},"schedule":{"interval_seconds":36000}}',
             "оставь комментарий t.me/chan/5 через 10 часов")
    assert p.action == "comment_once"
    assert (p.schedule.max_runs, p.schedule.start_delay_seconds) == (1, 36000)


def test_explicit_count_makes_loop():
    p = plan('{"action":"comment_once","target":{},"schedule":{"max_runs":5}}',
             "оставь 5 комментариев t.me/chan/5")
    assert (p.action, p.schedule.max_runs) == ("comment_loop", 5)


def test_unlimited_count_kept():
    p = plan('{"action":"comment_loop","target":{},"schedule":{"max_runs":0,"interval_seconds":30}}',
             "комментируй t.me/chan/5 каждые 30 секунд бесконечно")
    assert (p.action, p.schedule.max_runs, p.schedule.interval_seconds) == ("comment_loop", 0, 30)


def test_ask_needs_no_target():
    p = plan('{"action":"ask","text":{"mode":"fixed","fixed":"2+2?"}}', "сколько будет 2+2")
    assert p.action == "ask" and p.text.fixed == "2+2?"


def test_react_requires_post_and_keeps_emoji():
    p = plan('{"action":"react","target":{"emoji":"🔥"}}', "поставь огонь на t.me/chan/5")
    assert (p.action, p.target.post_id, p.target.emoji) == ("react", 5, "🔥")
    assert plan('{"action":"react","target":{"emoji":"🔥"}}', "поставь огонь").action == "noop"


def test_poll_gets_default_options():
    p = plan('{"action":"send_poll","target":{}}', "создай опрос в t.me/chan/5")
    assert p.action == "send_poll" and p.target.options == ["Да", "Нет"]
    assert p.text.instruction


def test_count_and_read_ignores_post():
    p = plan('{"action":"read_messages","target":{"count":20}}',
             "прочитай последние 20 сообщений t.me/chan/5")
    assert p.action == "read_messages"
    assert p.target.count == 20 and p.target.post_id is None


def test_history_is_passed_and_ref_recovered():
    seen = {}

    class RecLLM:
        async def json(self, system, user):
            seen["user"] = user
            return '{"action":"comment_once","target":{}}'

    history = [{"role": "user", "text": "комментируй t.me/chan/5 через 5 минут"},
               {"role": "bot", "text": "Задача #1 создана"}]
    p, _ = asyncio.run(make_plan(RecLLM(), "а теперь каждые 10 минут", None, None, history))
    assert "История диалога" in seen["user"]
    assert p.action == "comment_loop" and p.target.post_id == 5


def test_history_helps_memory_but_typing_does_not_break():
    from app.storage import Storage

    async def go():
        st = await Storage(":memory:").open()
        await st.add_message("user", "меня зовут Глеб")
        await st.add_message("bot", "Запомнил")
        rows = await st.history(limit=8)
        await st.close()
        return rows

    rows = asyncio.run(go())
    assert [r["text"] for r in rows] == ["меня зовут Глеб", "Запомнил"]
