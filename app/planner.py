import json
import re

from pydantic import ValidationError

from app.schemas import Plan
from app.tglink import PostRef, find_refs, parse_ref

PROMPT = """Ты планировщик команд для Telegram. Верни ТОЛЬКО JSON:
{"action":"comment_loop|comment_once|send_message|reply_message|read_messages|update_task|cancel_task|pause_task|resume_task|help|noop",
"target":{"link":null,"chat":null,"post_id":null,"query":null,"task_id":null},
"text":{"mode":"generate|fixed","instruction":null,"fixed":null,"language":"ru"},
"schedule":{"start_delay_seconds":null,"interval_seconds":null,"max_runs":null,"jitter_seconds":null},
"dry_run":false,"explanation":"что понял, по-русски"}
Время переводи в секунды. Не сказано — null. Для update_task заполняй только изменяемые поля и task_id из контекста.
Нет цели или непонятно — action="noop" и вопрос в explanation. Никогда не выдумывай post_id."""


def extract_json(raw: str) -> dict:
    start = (raw or "").find("{")
    if start < 0:
        raise ValueError("no JSON")
    return json.JSONDecoder().raw_decode(raw[start:])[0]


def noop(question: str) -> Plan:
    return Plan(action="noop", explanation=question)


def normalize(plan: Plan, user_text: str, context_ref: PostRef | None = None) -> tuple[Plan, list[str]]:
    """Apply defaults and reject targets the user never gave. Returns (plan, notes)."""
    notes: list[str] = []
    if plan.action in ("help", "noop"):
        return plan, notes
    if plan.action.endswith("_task"):
        if not plan.target.task_id:
            return noop("Для какой задачи? Ответьте на отчёт о ней или используйте /list."), notes
    else:
        refs = find_refs(user_text)
        wanted = parse_ref(plan.target.link or "") or parse_ref(plan.target.chat or "")
        ref = next((r for r in refs if wanted and r.key == wanted.key), None)
        ref = ref or (refs[0] if refs else context_ref)
        if ref is None:
            return noop("Не вижу цели. Пришлите ссылку на пост или чат."), notes
        post_id = ref.post_id
        # An id from the LLM is accepted only if the user literally typed that number.
        if post_id is None and str(plan.target.post_id) in re.findall(r"\d+", user_text):
            post_id = plan.target.post_id
        if post_id is None and plan.action in ("comment_loop", "comment_once", "reply_message"):
            return noop("Нужна ссылка на конкретный пост или сообщение."), notes
        plan.target.chat, plan.target.post_id = str(ref.chat), post_id
        plan.target.link = PostRef(ref.chat, post_id).link
        if plan.action == "read_messages":
            return plan, notes
        if plan.text.mode == "fixed" and not (plan.text.fixed or "").strip():
            return noop("Какой именно текст отправить?"), notes
        if plan.text.mode == "generate" and not plan.text.instruction:
            return noop("О чём должен быть текст?"), notes

    s = plan.schedule
    if s.interval_seconds is not None and s.interval_seconds < 60:
        s.interval_seconds = 60
        notes.append("Интервал поднят до минимума 60 с.")
    if plan.action.endswith("_task"):
        return plan, notes
    if plan.action != "comment_loop":
        s.max_runs = s.max_runs or 1
    elif s.max_runs is None:
        s.max_runs = 100
        notes.append("Число запусков не указано: 100.")
    if s.interval_seconds is None:
        s.interval_seconds = 600
        if s.max_runs > 1:
            notes.append("Интервал не указан: 10 минут.")
    s.start_delay_seconds = s.start_delay_seconds or 0
    if s.jitter_seconds is None:
        s.jitter_seconds = min(s.interval_seconds // 5, 300)
    return plan, notes


async def make_plan(llm, user_text: str, context: dict | None = None,
                    context_ref: PostRef | None = None) -> tuple[Plan, list[str]]:
    message = user_text
    if context:
        message += "\nКонтекст задачи: " + json.dumps(context, ensure_ascii=False)
    if context_ref:
        message += f"\nЦель из пересланного поста: {context_ref.link}"
    for _ in range(2):
        try:
            plan = Plan.model_validate(extract_json(await llm.json(PROMPT, message)))
        except (ValueError, ValidationError):
            continue
        if context and plan.action.endswith("_task"):
            plan.target.task_id = context["id"]
        return normalize(plan, user_text, context_ref)
    return noop("Не смог разобрать ответ модели. Переформулируйте команду."), []
