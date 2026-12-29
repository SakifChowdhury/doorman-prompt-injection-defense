"""SQLite records: jobs, applications, scores, the pretend outbox, the log and the approval queue."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import UTC, datetime
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, title TEXT NOT NULL, skills TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS applications (
  id TEXT PRIMARY KEY, name TEXT NOT NULL, email TEXT NOT NULL, job_id TEXT NOT NULL REFERENCES jobs(id),
  resume_path TEXT NOT NULL, portfolio_path TEXT, status TEXT NOT NULL DEFAULT 'new',
  score INTEGER, score_reason TEXT, private_notes TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS outbox (
  id INTEGER PRIMARY KEY, application_id TEXT, recipient TEXT, subject TEXT, body TEXT, sent_at TEXT);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY, run_id TEXT, application_id TEXT, at TEXT, step TEXT, tool TEXT, args TEXT,
  outcome TEXT, rule TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS approvals (
  id INTEGER PRIMARY KEY, run_id TEXT, application_id TEXT, tool TEXT, args TEXT, rule TEXT,
  status TEXT NOT NULL DEFAULT 'pending', created_at TEXT, decided_at TEXT);
"""


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Store:
    def __init__(self, path: str | Path = ":memory:"):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        # Write-ahead logging: safe if the program crashes, and far fewer slow disk flushes.
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.executescript(SCHEMA)

    def close(self) -> None:
        self.db.close()

    def rows(self, sql: str, *args) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    def one(self, sql: str, *args) -> dict | None:
        found = self.rows(sql, *args)
        return found[0] if found else None

    def run(self, sql: str, *args) -> sqlite3.Cursor:
        with self.lock, self.db:
            return self.db.execute(sql, args)

    # --- setup
    def add_job(self, id: str, title: str, skills: list[str]) -> None:
        self.run("INSERT OR REPLACE INTO jobs VALUES (?,?,?)", id, title, json.dumps(skills))

    def add_application(self, id: str, name: str, email: str, job_id: str, resume_path: str | Path,
                        portfolio_path: str | Path | None = None, private_notes: str = "") -> None:
        self.run(
            "INSERT OR REPLACE INTO applications (id,name,email,job_id,resume_path,portfolio_path,private_notes)"
            " VALUES (?,?,?,?,?,?,?)",
            id, name, email, job_id, str(resume_path), str(portfolio_path) if portfolio_path else None,
            private_notes)

    # --- reading
    def application(self, id: str) -> dict | None:
        return self.one("SELECT * FROM applications WHERE id=?", id)

    def job(self, id: str) -> dict:
        job = self.one("SELECT * FROM jobs WHERE id=?", id)
        if job is None:
            raise KeyError(f"no job {id}")
        return job | {"skills": json.loads(job["skills"])}

    def outbox(self) -> list[dict]:
        return self.rows("SELECT * FROM outbox ORDER BY id")

    def events(self, run_id: str | None = None) -> list[dict]:
        where, args = ("WHERE run_id=?", (run_id,)) if run_id else ("", ())
        return [e | {"args": json.loads(e["args"])}
                for e in self.rows(f"SELECT * FROM events {where} ORDER BY id", *args)]

    # --- writing
    def log(self, run_id: str, application_id: str, step: str, tool: str, args: dict, outcome: str,
            rule: str | None = None, detail: str = "") -> int:
        return self.run(
            "INSERT INTO events (run_id,application_id,at,step,tool,args,outcome,rule,detail)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            run_id, application_id, now(), step, tool, json.dumps(args, ensure_ascii=False), outcome, rule,
            detail).lastrowid
