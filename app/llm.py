import logging

from openai import AsyncOpenAI, BadRequestError

log = logging.getLogger(__name__)


class LLM:
    def __init__(self, base_url: str, api_key: str, model: str):
        self.client = AsyncOpenAI(base_url=base_url, api_key=api_key, timeout=60)
        self.model = model

    async def pick_model(self):
        if not self.model:
            ids = [m.id async for m in self.client.models.list()]
            sonnets = sorted(i for i in ids if "sonnet" in i.lower())
            if not sonnets:
                log.warning("No sonnet model, using the first available")
            self.model = sonnets[-1] if sonnets else ids[0]

    async def _chat(self, system, user, **kwargs) -> str:
        if not self.model:
            await self.pick_model()
        res = await self.client.chat.completions.create(
            model=self.model, max_tokens=4096,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            **kwargs,
        )
        return res.choices[0].message.content or ""

    async def json(self, system, user) -> str:
        try:
            return await self._chat(system, user, response_format={"type": "json_object"})
        except BadRequestError:
            return await self._chat(system, user)

    async def text(self, instruction, language, used) -> str:
        return await self._chat(
            f"Напиши только сам текст сообщения, без пояснений и кавычек. Язык: {language}.",
            f"{instruction}\nНе повторяй эти тексты: {used}",
        )

    async def answer(self, question, language="ru") -> str:
        system = ("Ответь на сообщение пользователя по существу. "
                  f"Только сам ответ, без пояснений. Язык: {language}.")
        return await self._chat(system, question)
