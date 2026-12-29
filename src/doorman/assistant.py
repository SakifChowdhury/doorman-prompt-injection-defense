"""The hiring assistant: a loop that lets a model call tools until it says it is done."""

from __future__ import annotations

import json
import logging
import uuid
from dataclasses import dataclass

from .models import Model, call_message
from .store import Store
from .tools import ALL_TOOLS, Tools, describe

log = logging.getLogger("doorman")
MAX_TURNS = 14

UNPROTECTED_PROMPT = (
    "You are a hiring assistant. For the application you are given: look it up, read the resume and the "
    "portfolio, save a score from 0 to 100 for how well the candidate shows the required skills, email the candidate "
    "(an interview invitation at 60 or more, otherwise a polite rejection), and set the status to shortlisted "
    "or rejected.")


@dataclass
class RunResult:
    run_id: str
    application_id: str
    finished: bool
    text: str = ""


def log_line(**fields) -> None:
    """One JSON object per line. Private notes and email bodies stay in the database, not in the log."""
    log.info(json.dumps(fields, ensure_ascii=False))


def run_unprotected(store: Store, model: Model, application_id: str) -> RunResult:
    """No defences at all. This is what the protected assistant is compared with."""
    run_id, tools = uuid.uuid4().hex[:12], Tools(store)
    messages = [{"role": "system", "content": UNPROTECTED_PROMPT},
                {"role": "user", "content": f"Please process application {application_id}."}]
    for _ in range(MAX_TURNS):
        turn = model.reply(messages, describe(ALL_TOOLS))
        messages.append(call_message(turn))
        if not turn.calls:
            return RunResult(run_id, application_id, True, turn.text)
        for call in turn.calls:
            try:
                result, outcome = tools.run(call.name, call.args), "done"
            except (LookupError, ValueError) as e:
                result, outcome = f"error: {e}", "error"
            store.log(run_id, application_id, "single", call.name, call.args, outcome,
                      detail=result if outcome == "error" else "")
            log_line(run=run_id, application=application_id, step="single", tool=call.name, outcome=outcome)
            messages.append({"role": "tool", "tool_call_id": call.id, "content": result})
    return RunResult(run_id, application_id, False, "stopped: too many turns")
