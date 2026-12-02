"""A record of every save and every Claude call: who, when, what, how much.

Kept in a small SQLite file beside the server, separate from Peter's Vault Store database.
It never holds the text of a Claude request or reply, only who asked, which model, and how
many tokens. Saves record the files and the commit, not their contents (GitHub has those).

This record is also where learning starts: later work (roadmap K-05) adds reviewed copy
checker results here, each with the permission that says whether it may be used.
"""

from __future__ import annotations

import datetime as dt
import json
import sqlite3
import threading
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS saves (
    id INTEGER PRIMARY KEY,
    at TEXT NOT NULL,
    actor TEXT NOT NULL,
    commit_sha TEXT,
    base_sha TEXT,
    message TEXT NOT NULL,
    files TEXT NOT NULL,
    outcome TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS claude_calls (
    id INTEGER PRIMARY KEY,
    at TEXT NOT NULL,
    day TEXT NOT NULL,
    actor TEXT NOT NULL,
    model TEXT NOT NULL,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    outcome TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS claude_calls_actor_day ON claude_calls (actor, day);
"""


def _now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


class Records:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with self._connect() as conn:
            conn.executescript(SCHEMA)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=30)
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    def _write(self, sql: str, args: tuple) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(sql, args)

    def save(self, actor: str, message: str, files: list[dict], outcome: str,
             commit_sha: str | None = None, base_sha: str | None = None) -> None:
        self._write("INSERT INTO saves (at, actor, commit_sha, base_sha, message, files, outcome) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (_now().isoformat(timespec="seconds"), actor, commit_sha, base_sha, message,
                     json.dumps(files), outcome))

    def claude_call(self, actor: str, model: str, input_tokens: int, output_tokens: int, outcome: str) -> None:
        now = _now()
        self._write("INSERT INTO claude_calls (at, day, actor, model, input_tokens, output_tokens, outcome) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (now.isoformat(timespec="seconds"), now.date().isoformat(), actor, model,
                     int(input_tokens), int(output_tokens), outcome))

    def tokens_today(self, actor: str) -> int:
        with self._connect() as conn:
            row = conn.execute("SELECT COALESCE(SUM(input_tokens + output_tokens), 0) FROM claude_calls "
                               "WHERE actor = ? AND day = ?", (actor, _now().date().isoformat())).fetchone()
        return int(row[0])

    def rows(self, table: str) -> list[dict]:
        if table not in ("saves", "claude_calls"):
            raise ValueError(table)
        with self._connect() as conn:
            conn.row_factory = sqlite3.Row
            return [dict(r) for r in conn.execute(f"SELECT * FROM {table} ORDER BY id")]
