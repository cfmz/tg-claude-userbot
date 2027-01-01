from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    tg_bot_token: str
    tg_api_id: int
    tg_api_hash: str
    tg_phone: str = ""
    tg_session: str = ""
    owner_id: int | None = None
    llm_base_url: str
    llm_api_key: str
    llm_model: str = ""
    dry_run: bool = False
    notify: str = "each"
    db_path: str = "/data/bot.sqlite3"
    log_level: str = "INFO"
    log_file: str = ""
    tz: str = "Europe/Samara"
    port: int = 0
    keepalive_url: str = ""
    keepalive_interval: int = 600
    state_repo: str = ""
    state_token: str = ""
    state_sync_interval: int = 300
    startup_delay: int = 0
    github_repo: str = ""

    @field_validator("owner_id", mode="before")
    @classmethod
    def empty_owner(cls, v):
        return None if v in ("", None) else v

    @field_validator("port", mode="before")
    @classmethod
    def empty_port(cls, v):
        return 0 if v in ("", None) else v
