import random
import re

WORDS = [
    "река", "небо", "книга", "ветер", "лимон", "окно", "сад", "мост", "чай", "лес",
    "огонь", "камень", "песня", "утро", "снег", "трава", "облако", "фонарь", "парус",
    "ключ", "берег", "туман", "клён", "маяк", "поле",
]


def clean(text: str) -> str:
    text = re.sub(r"[\"«»“”„]", "", text or "")
    return re.sub(r"\s+", " ", text).strip()[:3800].rstrip()


def fallback(used: list[str]) -> str:
    for _ in range(20):
        text = " ".join(random.sample(WORDS, 3))
        if text not in used:
            break
    return text


async def generate(llm, instruction: str, language: str, used: list[str]) -> str:
    for _ in range(3):
        try:
            text = clean(await llm.text(instruction, language, used))
        except Exception:
            continue
        if text and text not in used:
            return text
    return fallback(used)
