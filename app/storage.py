import time
from pathlib import Path

import aiosqlite

SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks(
  id INTEGER PRIMARY KEY AUTOINCREMENT, action TEXT, target_json TEXT, text_mode TEXT,
  instruction TEXT, fixed_text TEXT, interval_seconds INTEGER, jitter_seconds INTEGER,
  max_runs INTEGER, runs_done INTEGER DEFAULT 0, next_run_at REAL, status TEXT DEFAULT 'active',
  dry_run INTEGER DEFAULT 0, pending_text TEXT, failures INTEGER DEFAULT 0,
  created_at REAL, updated_at REAL);
CREATE TABLE IF NOT EXISTS runs(
  id INTEGER PRIMARY KEY AUTOINCREMENT, task_id INTEGER, started_at REAL, ok INTEGER,
  text TEXT, error TEXT, channel TEXT, sent INTEGER);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS messages(
  id INTEGER PRIMARY KEY AUTOINCREMENT, role TEXT, text TEXT, created_at REAL);
"""


class Storage:
    def __init__(self, path: str):
        self.path = path
        self.db = None

    async def open(self):
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.db = await aiosqlite.connect(self.path)
        self.db.row_factory = aiosqlite.Row
        await self.db.executescript(SCHEMA)
        await self.db.commit()
        return self

    async def close(self):
        await self.db.close()

    async def _all(self, sql, args=()):
        async with self.db.execute(sql, args) as cur:
            return [dict(r) for r in await cur.fetchall()]

    async def _exec(self, sql, args=()):
        cur = await self.db.execute(sql, args)
        await self.db.commit()
        return cur.lastrowid

    async def add_task(self, **fields) -> int:
        now = time.time()
        fields.update(created_at=now, updated_at=now)
        cols = ",".join(fields)
        marks = ",".join("?" * len(fields))
        return await self._exec(f"INSERT INTO tasks({cols}) VALUES({marks})", tuple(fields.values()))

    async def update(self, task_id: int, **fields):
        fields["updated_at"] = time.time()
        sets = ",".join(f"{k}=?" for k in fields)
        await self._exec(f"UPDATE tasks SET {sets} WHERE id=?", (*fields.values(), task_id))

    async def task(self, task_id: int):
        rows = await self._all("SELECT * FROM tasks WHERE id=?", (task_id,))
        return rows[0] if rows else None

    async def tasks(self, limit=20):
        return await self._all(
            "SELECT * FROM tasks ORDER BY status IN ('active','paused') DESC, id DESC LIMIT ?", (limit,)
        )

    async def due(self, now: float):
        return await self._all(
            "SELECT * FROM tasks WHERE status='active' AND next_run_at<=? ORDER BY next_run_at", (now,)
        )

    async def active_count(self) -> int:
        return (await self._all("SELECT COUNT(*) n FROM tasks WHERE status='active'"))[0]["n"]

    async def add_run(self, task_id, started_at, ok, text, error, channel, sent):
        await self._exec(
            "INSERT INTO runs(task_id,started_at,ok,text,error,channel,sent) VALUES(?,?,?,?,?,?,?)",
            (task_id, started_at, int(ok), text, error, channel, int(sent)),
        )

    async def runs(self, task_id, limit=5):
        return await self._all("SELECT * FROM runs WHERE task_id=? ORDER BY id DESC LIMIT ?", (task_id, limit))

    async def texts(self, task_id, limit=10):
        return [r["text"] for r in await self.runs(task_id, limit) if r["text"]]

    async def sent_since(self, since: float, channel: str | None = None):
        sql, args = "SELECT started_at FROM runs WHERE sent=1 AND started_at>?", [since]
        if channel:
            sql, args = sql + " AND channel=?", args + [channel]
        return sorted(r["started_at"] for r in await self._all(sql, args))

    async def get(self, key: str):
        rows = await self._all("SELECT value FROM settings WHERE key=?", (key,))
        return rows[0]["value"] if rows else None

    async def set(self, key: str, value: str):
        await self._exec("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (key, value))

    async def add_message(self, role: str, text: str):
        await self._exec("INSERT INTO messages(role,text,created_at) VALUES(?,?,?)",
                         (role, text, time.time()))

    async def history(self, limit=8):
        rows = await self._all("SELECT role,text FROM messages ORDER BY id DESC LIMIT ?", (limit,))
        return list(reversed(rows))
