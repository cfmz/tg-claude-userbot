from typing import Literal

from pydantic import BaseModel, Field

Action = Literal[
    "comment_loop", "comment_once", "send_message", "reply_message", "read_messages",
    "search_messages", "list_dialogs", "chat_info", "react", "delete_messages",
    "edit_message", "forward_messages", "pin_message", "unpin_message", "send_poll",
    "send_file", "mark_read", "join_chat", "leave_chat", "ask",
    "update_task", "cancel_task", "pause_task", "resume_task", "help", "noop",
]


class Target(BaseModel):
    link: str | None = None
    chat: str | None = None
    post_id: int | None = None
    query: str | None = None
    task_id: int | None = None
    emoji: str | None = None
    to_chat: str | None = None
    options: list[str] | None = None
    media_url: str | None = None
    count: int | None = Field(None, ge=1, le=500)


class Text(BaseModel):
    mode: Literal["generate", "fixed"] = "generate"
    instruction: str | None = None
    fixed: str | None = None
    language: str | None = "ru"


class Schedule(BaseModel):
    start_delay_seconds: int | None = Field(None, ge=0)
    interval_seconds: int | None = Field(None, ge=0)
    max_runs: int | None = Field(None, ge=0)  # 0 = без ограничений
    jitter_seconds: int | None = Field(None, ge=0)


class Plan(BaseModel):
    action: Action
    target: Target = Field(default_factory=Target)
    text: Text = Field(default_factory=Text)
    schedule: Schedule = Field(default_factory=Schedule)
    dry_run: bool = False
    explanation: str = ""
