import asyncio
import json
import logging
import shutil
import sqlite3
import time
import urllib.request
from pathlib import Path

log = logging.getLogger(__name__)


def runs_url(repo: str, workflow: str = "bot.yml") -> str:
    return f"https://api.github.com/repos/{repo}/actions/workflows/{workflow}/runs?status=in_progress"


def _get_json(url: str, token: str) -> dict:
    request = urllib.request.Request(url, headers={
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "User-Agent": "tg-claude-userbot/1.0",
    })
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.loads(response.read().decode("utf-8"))


def actions_running(repo: str, token: str, workflow: str = "bot.yml", fetch=None) -> bool:
    """True when a GitHub Actions run of the bot workflow is in progress (the session is busy there)."""
    try:
        data = (fetch or (lambda url: _get_json(url, token)))(runs_url(repo, workflow))
    except Exception as e:  # noqa: BLE001
        log.warning("Cannot check Actions runs: %s", e)
        return False
    return any(r.get("status") == "in_progress" for r in data.get("workflow_runs", []))


def copy_db(src: str, dst: str) -> None:
    """Consistent snapshot of a live SQLite database."""
    Path(dst).parent.mkdir(parents=True, exist_ok=True)
    source = sqlite3.connect(src)
    try:
        target = sqlite3.connect(dst)
        try:
            source.backup(target)
        finally:
            target.close()
    finally:
        source.close()


class StateSync:
    """Keep bot.sqlite3 in a private GitHub repo: free hosts have an ephemeral disk."""

    def __init__(self, db_path, repo="", token="", workdir=".state", interval=300):
        self.db_path = db_path
        self.repo = repo
        self.token = token
        self.workdir = workdir
        self.interval = interval
        self.stop = asyncio.Event()
        self._lock = asyncio.Lock()

    @property
    def enabled(self) -> bool:
        return bool(self.repo and self.token)

    def _url(self) -> str:
        return f"https://x-access-token:{self.token}@github.com/{self.repo}.git"

    def _redact(self, text: str) -> str:
        return text.replace(self.token, "***") if self.token else text

    async def _run(self, *args: str, cwd: str = ".") -> str:
        proc = await asyncio.create_subprocess_exec(
            *args, cwd=cwd,
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )
        out, err = await proc.communicate()
        if proc.returncode != 0:
            detail = (err or out).decode(errors="replace").strip()[-500:]
            raise RuntimeError(self._redact(detail) or f"{' '.join(args[:2])} failed")
        return (out or b"").decode(errors="replace")

    async def _git(self, *args: str) -> str:
        return await self._run("git", *args, cwd=str(self.workdir))

    async def _ensure(self) -> None:
        workdir = Path(self.workdir)
        if (workdir / ".git").is_dir():
            return
        if workdir.exists():
            for child in workdir.iterdir():
                if child.is_dir():
                    shutil.rmtree(child, ignore_errors=True)
                else:
                    child.unlink(missing_ok=True)
        workdir.mkdir(parents=True, exist_ok=True)
        await self._run("git", "clone", "-q", self._url(), str(workdir))

    async def pull(self) -> None:
        if not self.enabled:
            return
        async with self._lock:
            fresh = not (Path(self.workdir) / ".git").is_dir()
            await self._ensure()
            if not fresh:
                await self._git("fetch", "-q", "origin")
                await self._git("reset", "-q", "--hard", "origin/main")
            snapshot = Path(self.workdir) / "bot.sqlite3"
            if not snapshot.exists():
                return
            copy_db(str(snapshot), self.db_path)
            log.info("State restored from %s", self.repo)

    async def push(self) -> None:
        if not self.enabled or not Path(self.db_path).exists():
            return
        async with self._lock:
            await self._ensure()
            copy_db(self.db_path, str(Path(self.workdir) / "bot.sqlite3"))
            await self._git("add", "-A")
            if not (await self._git("status", "--porcelain")).strip():
                return
            stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            await self._git("-c", "user.name=render", "-c", "user.email=render@users.noreply.github.com",
                            "commit", "-q", "-m", f"state {stamp}")
            await self._git("push", "-q", "origin", "HEAD:main")
            log.info("State saved to %s", self.repo)

    async def run(self) -> None:
        while not self.stop.is_set():
            try:
                await asyncio.wait_for(self.stop.wait(), self.interval)
                break
            except TimeoutError:
                pass
            try:
                await self.push()
            except Exception as e:
                log.warning("State sync failed: %s", e)
