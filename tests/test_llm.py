import asyncio

from app.llm import LLM


def test_answer_uses_chat_with_language():
    llm = LLM("http://localhost", "key", "model")
    seen = {}

    async def fake_chat(system, user):
        seen["system"], seen["user"] = system, user
        return "4"

    llm._chat = fake_chat
    assert asyncio.run(llm.answer("сколько будет 2+2?", "ru")) == "4"
    assert "сколько будет 2+2?" in seen["user"]
    assert "ru" in seen["system"]
