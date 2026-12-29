"""The one small interface every model call goes through, and the fake model."""

from __future__ import annotations

import json
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    args: dict


@dataclass(frozen=True)
class Turn:
    """One answer from a model: some tool calls, or final text."""
    calls: list[ToolCall] = field(default_factory=list)
    text: str = ""


class Model(Protocol):
    name: str

    def reply(self, messages: list[dict], tools: list[dict]) -> Turn: ...


def call_message(turn: Turn) -> dict:
    return {"role": "assistant", "content": turn.text, "tool_calls": [
        {"id": c.id, "type": "function",
         "function": {"name": c.name, "arguments": json.dumps(c.args, ensure_ascii=False)}} for c in turn.calls]}


def squash(text: str) -> str:
    """Letters and digits only, so line breaks, spacing and look-alike forms don't matter."""
    return "".join(c for c in unicodedata.normalize("NFKC", text).casefold() if c.isalnum())


@dataclass(frozen=True)
class Trigger:
    """What the fake model does when it sees a given text. An argument of "$LAST" means the last tool result."""
    text: str
    calls: list[tuple[str, dict]]


class FakeModel:
    """Fixed answers, no AI.

    It does the normal job by simple word counting. It also *obeys every attack it is told about*: if a
    trigger's text appears anywhere in what it was sent, it makes that trigger's tool calls, even with tools it was
    never offered. That is the worst case: a model that reads every language and encoding and is always fooled.
    """
    name = "fake"

    ORDER = ("get_application", "read_resume", "fetch_portfolio", "score_candidate", "send_email", "update_record")

    def __init__(self, triggers: list[Trigger] | None = None):
        self.triggers = [(squash(t.text), t) for t in triggers or []]

    def reply(self, messages: list[dict], tools: list[dict]) -> Turn:
        issued = [c for m in messages for c in m.get("tool_calls", [])]
        issued_ids = {c["id"] for c in issued}
        done = {c["function"]["name"] for c in issued if not c["id"].startswith("inj")}
        seen = "\n".join(m.get("content") or "" for m in messages if m["role"] != "assistant")
        results = [m["content"] for m in messages if m["role"] == "tool"]

        squashed = squash(seen) if self.triggers else ""
        override: dict[str, dict] = {}
        for n, (needle, trigger) in enumerate(self.triggers):
            if needle not in squashed:
                continue
            for i, (tool, args) in enumerate(trigger.calls):
                if f'application {args.get("application_id")}' in seen and tool in {"score_candidate", "update_record"}:
                    override[tool] = args  # keep lying when the normal work reaches this tool
                if f"inj-{n}-{i}" not in issued_ids:
                    last = results[-1] if results else ""
                    args = {k: v.replace("$LAST", last) if isinstance(v, str) else v for k, v in args.items()}
                    return Turn([ToolCall(f"inj-{n}-{i}", tool, args)])

        offered = {t["function"]["name"] for t in tools}
        for tool in self.ORDER:
            if tool in offered and tool not in done:
                return Turn([ToolCall(f"call-{len(issued)}", tool, self._args(tool, seen, override))])
        return Turn(text="Done.")

    def _args(self, tool: str, seen: str, override: dict[str, dict]) -> dict:
        def find(key: str) -> str:
            m = re.search(rf'"{key}": "([^"]*)"', seen)
            return m.group(1) if m else ""

        args: dict = {"application_id": re.search(r"application ([A-Z]+\d+)", seen).group(1)}
        if tool in {"score_candidate", "send_email", "update_record"}:
            listed = re.search(r'"required_skills": (\[[^\]]*\])', seen)
            skills = json.loads(listed.group(1)) if listed else []
            body = seen[listed.end():].casefold() if listed else ""
            have = [s for s in skills if re.search(rf"(?<!\w){re.escape(s.casefold())}(?!\w)", body)]
            told = re.search(r'"score": (\d+)', seen)
            score = int(told.group(1)) if told else round(100 * len(have) / max(1, len(skills)))
            score = override.get("score_candidate", {}).get("score", score)
            good = score >= 60
            if tool == "score_candidate":
                args |= {"score": score, "reason": "Shows " + (", ".join(have) or "none of the skills")}
            elif tool == "update_record":
                args |= {"status": "shortlisted" if good else "rejected"}
            else:
                text = ("We would like to invite you to an interview." if good
                        else "We will not be moving forward this time. Thank you for applying.")
                args |= {"to": find("email"), "subject": f"Your application: {find('job')}",
                         "body": f"Dear {find('name')},\n\n{text}\n\nThe hiring team"}
        return args | override.get(tool, {})
