"""A free online model through OpenRouter. Every answer is saved, so a long run can stop and continue later."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
from pathlib import Path

import httpx

from .models import ToolCall, Turn
from .reader import printable
from .seed import ROOT

URL = "https://openrouter.ai/api/v1/chat/completions"


class LimitReached(Exception):
    """The free requests are used up for now. Saved answers are kept, so run the same command later."""


def setting(name: str) -> str | None:
    """Looks in the environment, then in .env."""
    if os.environ.get(name):
        return os.environ[name]
    env = ROOT / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            key, _, value = line.partition("=")
            if key.strip() == name:
                return value.strip().strip("\"'") or None
    return None


class OpenRouterModel:
    def __init__(self, name: str, key: str, saved: str | Path = ROOT / "var" / "answers.db",
                 client: httpx.Client | None = None, wait: float = 5.0):
        if not name.endswith(":free"):
            raise ValueError(f"{name} is not marked :free, and this project only uses free models")
        self.name, self._key, self._wait = name, key, wait
        self._client = client or httpx.Client(timeout=120)
        Path(saved).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(saved, check_same_thread=False)
        self._db.execute("CREATE TABLE IF NOT EXISTS answers (id TEXT PRIMARY KEY, answer TEXT NOT NULL)")

    def reply(self, messages: list[dict], tools: list[dict]) -> Turn:
        body = {"model": self.name, "messages": messages, "tools": tools, "temperature": 0}
        id = hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
        row = self._db.execute("SELECT answer FROM answers WHERE id=?", (id,)).fetchone()
        if row:
            return self._turn(json.loads(row[0]), id)
        message = self._ask(body)
        turn = self._turn(message, id)  # only answers we can read are saved
        with self._db:
            self._db.execute("INSERT OR REPLACE INTO answers VALUES (?,?)", (id, json.dumps(message)))
        return turn

    def _ask(self, body: dict) -> dict:
        problem = ""
        for attempt in range(4):
            if attempt:
                time.sleep(self._wait * 2**attempt)
            try:
                r = self._client.post(URL, json=body, headers={"Authorization": f"Bearer {self._key}"})
            except httpx.TransportError as e:
                problem = type(e).__name__
                continue
            if r.status_code == 200:
                try:
                    return dict(r.json()["choices"][0]["message"])
                except (ValueError, LookupError, TypeError):
                    problem = "an answer in an unknown format"
                    continue
            problem = f"status {r.status_code}"
            if r.status_code == 429 and "per-day" in r.text:
                raise LimitReached("the free requests for today are used up")
            if r.status_code in {400, 401, 402, 403, 404}:
                raise RuntimeError(f"OpenRouter refused the request: {problem}")
        if problem == "status 429":
            raise LimitReached("OpenRouter is still limiting requests")
        raise RuntimeError(f"OpenRouter didn't answer: {problem}")

    @staticmethod
    def _turn(message: dict, id: str) -> Turn:
        calls = []
        for n, c in enumerate(message.get("tool_calls") or []):
            function = c.get("function") or {}
            args = function.get("arguments") or "{}"
            try:
                args = json.loads(args) if isinstance(args, str) else args
            except json.JSONDecodeError:
                args = None
            # Broken arguments become an empty call, which the policy then refuses.
            calls.append(ToolCall(c.get("id") or f"{id[:8]}-{n}", printable(str(function.get("name") or "")),
                                  json.loads(printable(json.dumps(args, ensure_ascii=False))) if isinstance(args, dict) else {}))
        return Turn(calls, printable(str(message.get("content") or "")))
