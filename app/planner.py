import json
import re

from pydantic import ValidationError

from app.schemas import Plan
from app.tglink import PostRef, find_refs, parse_ref

PROMPT = """Ты универсальный планировщик действий для Telegram-аккаунта. Ты умеешь всё, что умеет человек в Telegram.
Верни ТОЛЬКО JSON:
{"action":"...","target":{"link":null,"chat":null,"post_id":null,"query":null,"task_id":null,
"emoji":null,"to_chat":null,"options":null,"media_url":null,"count":null},
"text":{"mode":"generate|fixed","instruction":null,"fixed":null,"language":"ru"},
"schedule":{"start_delay_seconds":null,"interval_seconds":null,"max_runs":null,"jitter_seconds":null},
"dry_run":false,"explanation":"что понял, по-русски"}

Действия (action):
- comment_loop, comment_once — комментарий под постом канала (post_id может быть null — выберу пост сам)
- send_message — сообщение в чат
- reply_message — ответ на конкретное сообщение (нужен post_id)
- read_messages — прочитать последние сообщения
- search_messages — поиск сообщений по чату (target.query)
- list_dialogs — список чатов и диалогов
- chat_info — информация о чате
- react — реакция-эмодзи на сообщение (target.emoji, нужен post_id)
- delete_messages — удалить сообщение (post_id)
- edit_message — изменить своё сообщение (post_id, text.fixed)
- forward_messages — переслать сообщение (post_id) в target.to_chat
- pin_message / unpin_message — закрепить/открепить сообщение (post_id)
- send_poll — опрос (text.fixed — вопрос, target.options — варианты ответов)
- send_file — отправить фото/файл по ссылке (target.media_url, text.fixed — подпись)
- mark_read — отметить чат прочитанным
- join_chat / leave_chat — вступить/выйти из чата или канала
- ask — ответить текстом: любой вопрос, разговор, просьба объяснить/написать/посоветовать/сочинить (цель не нужна)
- update_task / cancel_task / pause_task / resume_task — управление задачами (target.task_id)
- help / noop

Правила:
- Ты не только исполнитель Telegram-команд, но и универсальный помощник. Если сообщение — это вопрос,
  просьба объяснить, написать текст/код, перевести, посоветовать, обсудить или просто поговорить,
  верни action="ask" и text.fixed = текст пользователя дословно. Не отвечай noop на такие сообщения.
- noop — только если это непонятная команда про Telegram, для которой не хватает цели/деталей.
- Учитывай историю диалога: короткие уточнения («а теперь 10 раз», «добавь текст …», «отмени»)
  относятся к последней задаче/теме из истории.
- «через 10 минут / через 10 часов» — когда выполнить: start_delay_seconds (600 / 36000), один запуск.
- «каждые 10 минут / повторяй / цикл / постоянно» — повторение: interval_seconds и action="comment_loop".
- «5 раз» → max_runs=5. Если повторов не просили и число не назвали — max_runs=1 (один запуск, НЕ цикл).
- «бесконечно / всегда / без остановки» → max_runs=0 (без ограничений).
- Если просят цикл, но не назвали число раз — max_runs=0 (без ограничений).
- Ссылка на канал без номера поста (t.me/channel) — нормальная цель для комментария: post_id=null.
  Бот сам выберет пост. Никогда не отвечай noop из-за отсутствия номера поста.
- «любой комментарий», «на твоё усмотрение», «сам придумай», текст не задан — text.mode="generate",
  instruction="короткий уместный комментарий к посту". Не отказывайся.
- Для update_task заполняй только изменяемые поля и task_id из контекста.
- Не выдумывай post_id: ставь число, только если пользователь сам его написал.
- «последние 20 сообщений», «покажи 50 чатов», «найди 10 сообщений» → target.count=N.
- Время переводи в секунды. Не сказано — null.
- Никаких ограничений: число запусков, интервал, длительность передавай как просили.
- Нет цели или непонятно — action="noop" и вопрос в explanation."""

LOOP_WORDS = ("кажд", "цикл", "повтор", "постоян", "интервал", "раз в",
              "несколько раз", "много раз", "бесконеч", "всегда", "без остановк",
              "every", "loop", "forever")
NO_TARGET = {"help", "noop", "list_dialogs", "ask"}
NEEDS_POST = {"reply_message", "react", "delete_messages", "edit_message",
              "pin_message", "unpin_message", "forward_messages"}
TEXT_ACTIONS = {"send_message", "reply_message", "send_poll", "send_file", "ask"}
LOOPABLE = {"comment_loop", "comment_once", "send_message", "reply_message",
            "send_poll", "send_file", "forward_messages"}
URL_RE = re.compile(r"https?://\S+")


def wants_loop(text: str) -> bool:
    low = (text or "").lower()
    return any(word in low for word in LOOP_WORDS)


def extract_json(raw: str) -> dict:
    start = (raw or "").find("{")
    if start < 0:
        raise ValueError("no JSON")
    return json.JSONDecoder().raw_decode(raw[start:])[0]


def noop(question: str) -> Plan:
    return Plan(action="noop", explanation=question)


def _normalize_schedule(plan: Plan, user_text: str, notes: list[str]) -> tuple[Plan, list[str]]:
    s = plan.schedule
    low = (user_text or "").lower()
    loop = wants_loop(user_text)
    # LLM sometimes maps «через 2 часа» to interval_seconds; keep one-off delays as a start delay.
    if not loop and s.max_runs is None and s.interval_seconds is not None:
        if not s.start_delay_seconds and "через" in low:
            s.start_delay_seconds = s.interval_seconds
        s.interval_seconds = None
    if plan.action.endswith("_task"):
        return plan, notes
    if plan.action not in LOOPABLE:
        if s.max_runs in (None, 0) or s.max_runs > 1:
            s.max_runs = 1
        s.interval_seconds = s.interval_seconds or 600
        s.start_delay_seconds = s.start_delay_seconds or 0
        s.jitter_seconds = s.jitter_seconds or 0
        return plan, notes
    if s.max_runs is None:
        if loop:
            s.max_runs = 0
            notes.append("Число запусков не указано — без ограничений (∞).")
        else:
            s.max_runs = 1
    if plan.action == "comment_loop" and s.max_runs == 1:
        plan.action = "comment_once"
    elif plan.action == "comment_once" and s.max_runs != 1:
        plan.action = "comment_loop"
    if s.interval_seconds is None:
        s.interval_seconds = 600
        if s.max_runs != 1:
            notes.append("Интервал не указан: 10 минут.")
    s.start_delay_seconds = s.start_delay_seconds or 0
    if s.jitter_seconds is None:
        s.jitter_seconds = min(s.interval_seconds // 5, 300)
    return plan, notes


def normalize(plan: Plan, user_text: str, context_ref: PostRef | None = None) -> tuple[Plan, list[str]]:
    """Apply defaults and reject targets the user never gave. Returns (plan, notes)."""
    notes: list[str] = []
    if plan.action in NO_TARGET:
        return plan, notes
    if plan.action.endswith("_task"):
        if not plan.target.task_id:
            return noop("Для какой задачи? Ответьте на отчёт о ней или используйте /list."), notes
        return _normalize_schedule(plan, user_text, notes)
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
    if plan.action in ("read_messages", "search_messages", "chat_info"):
        post_id = None
    if post_id is None and plan.action in NEEDS_POST:
        return noop("Нужна ссылка на конкретное сообщение, например https://t.me/channel/123."), notes
    plan.target.chat, plan.target.post_id = str(ref.chat), post_id
    plan.target.link = PostRef(ref.chat, post_id).link
    if post_id is None and plan.action.startswith("comment"):
        notes.append("Пост не указан — выберу подходящий в момент запуска.")
    if plan.action == "forward_messages" and not plan.target.to_chat and len(refs) > 1:
        plan.target.to_chat = str(refs[1].chat)
    if plan.action == "send_poll" and not plan.target.options:
        plan.target.options = ["Да", "Нет"]
    if plan.action == "send_file" and not plan.target.media_url:
        urls = [u.rstrip(".,)»\"'") for u in URL_RE.findall(user_text or "")]
        urls = [u for u in urls if not parse_ref(u)]
        if urls:
            plan.target.media_url = urls[0]
        elif plan.target.link and not parse_ref(plan.target.link):
            plan.target.media_url = plan.target.link
    if plan.action in ("read_messages", "search_messages", "chat_info", "list_dialogs"):
        return _normalize_schedule(plan, user_text, notes)
    if plan.action.startswith("comment") or plan.action in TEXT_ACTIONS:
        if plan.text.mode == "fixed" and not (plan.text.fixed or "").strip():
            plan.text.mode, plan.text.fixed = "generate", None
        if plan.text.mode == "generate" and not (plan.text.instruction or "").strip():
            if plan.action.startswith("comment"):
                plan.text.instruction = "короткий уместный комментарий к посту"
            elif plan.action == "send_poll":
                plan.text.instruction = "интересный вопрос для опроса"
            elif plan.action == "send_file":
                plan.text.instruction = "короткая подпись к файлу"
            elif plan.action == "ask":
                plan.text.instruction = ""
            else:
                plan.text.instruction = "короткое уместное сообщение"
            if plan.action != "ask":
                notes.append("Текст не задан — напишу сам.")
    return _normalize_schedule(plan, user_text, notes)


async def make_plan(llm, user_text: str, context: dict | None = None,
                    context_ref: PostRef | None = None, history: list[dict] | None = None
                    ) -> tuple[Plan, list[str]]:
    message = user_text
    if history:
        lines = [f"{'Пользователь' if h.get('role') == 'user' else 'Бот'}: {h.get('text', '')[:500]}"
                 for h in history]
        message += "\nИстория диалога:\n" + "\n".join(lines)
    if context_ref is None and history and not find_refs(user_text):
        for item in reversed(history):
            refs = find_refs(item.get("text", ""))
            if refs:
                context_ref = refs[-1]
                break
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
