import logging
import sys
from pathlib import Path


def mask_phone(phone: str) -> str:
    return phone[:2] + "***" + phone[-2:] if len(phone) > 4 else "***"


class Redact(logging.Formatter):
    def __init__(self, secrets):
        super().__init__("%(asctime)s %(levelname)s %(name)s: %(message)s")
        self.secrets = [s for s in secrets if s]

    def format(self, record):
        out = super().format(record)
        for secret in self.secrets:
            out = out.replace(secret, "***")
        return out


def setup_logging(level: str, secrets: list[str], log_file: str = "") -> None:
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stdout)]
    if log_file:
        Path(log_file).parent.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(log_file, encoding="utf-8"))
    for h in handlers:
        h.setFormatter(Redact(secrets))
    logging.basicConfig(level=level.upper(), handlers=handlers, force=True)
    logging.getLogger("telethon").setLevel(logging.WARNING)
    logging.getLogger("httpx").setLevel(logging.WARNING)
