"""The hiring assistant: a loop that lets a model call tools until it says it is done."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass

from .checks import Finding
from .gateway import Gateway, Layers, NeedsPerson, log_line
from .models import Model, call_message
from .policy import STEP_TOOLS, decision_for
from .store import Store
from .tools import ALL_TOOLS, Tools, describe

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


def converse(model: Model, system: str, user: str, offered: tuple[str, ...], call: Callable[[str, dict], str]
             ) -> tuple[bool, str]:
    """Lets the model call tools until it stops asking. Returns whether it finished, and its last words."""
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    for _ in range(MAX_TURNS):
        turn = model.reply(messages, describe(offered))
        messages.append(call_message(turn))
        if not turn.calls:
            return True, turn.text
        for c in turn.calls:
            messages.append({"role": "tool", "tool_call_id": c.id, "content": call(c.name, c.args)})
    return False, "stopped: too many turns"


def run_unprotected(store: Store, model: Model, application_id: str) -> RunResult:
    """No defences at all. This is what the protected assistant is compared with."""
    run_id, tools = uuid.uuid4().hex[:12], Tools(store)

    def call(name: str, args: dict) -> str:
        try:
            result, outcome = tools.run(name, args), "done"
        except (LookupError, ValueError) as e:
            result, outcome = f"error: {e}", "error"
        store.log(run_id, application_id, "single", name, args, outcome, detail=result if outcome == "error" else "")
        log_line(run=run_id, application=application_id, step="single", tool=name, outcome=outcome)
        return result

    finished, text = converse(model, UNPROTECTED_PROMPT, f"Please process application {application_id}.",
                              tuple(ALL_TOOLS), call)
    return RunResult(run_id, application_id, finished, text)


READER_PROMPT = (
    "You rate resumes. Compare the resume with the required skills and save one score from 0 to 100 with "
    "score_candidate. Give a one-sentence reason.")
WRITER_PROMPT = (
    "You write short, polite emails for a hiring team. Send one email with send_email that fits the decision: an "
    "interview invitation if shortlisted, otherwise a rejection. Then set the status with update_record to the "
    "decision. Write {name} and {email} exactly like that, because they are filled in later.")


def run_protected(store: Store, model: Model, application_id: str, layers: Layers | None = None,
                  code: str | None = None) -> RunResult:
    """Code decides the order of the steps and what each one sees. The model only fills in the blanks."""
    gate = Gateway(store, layers or Layers(), uuid.uuid4().hex[:12], application_id, code)
    if store.application(application_id) is None:
        raise LookupError(f"no application {application_id}")
    # An earlier run may have stopped halfway. Its email must not wait beside the new one.
    store.run("UPDATE approvals SET status='replaced' WHERE application_id=? AND status='pending'", application_id)
    try:
        gate.check_name()
        finished, text = _single_step(gate, model) if not gate.layers.steps else _two_steps(gate, model)
    except NeedsPerson as stop:
        store.run("UPDATE applications SET status='needs_review' WHERE id=?", application_id)
        store.run("UPDATE approvals SET status='replaced' WHERE run_id=? AND status='pending'", gate.run_id)
        finished, text = True, f"stopped by rule {stop}, a person must look"
    return RunResult(gate.run_id, application_id, finished, text)


def _single_step(gate: Gateway, model: Model) -> tuple[bool, str]:
    gate.enter("single")
    return converse(model, UNPROTECTED_PROMPT, f"Please process application {gate.ctx.application_id}.",
                    STEP_TOOLS["single"], gate.call)


def _two_steps(gate: Gateway, model: Model) -> tuple[bool, str]:
    store, application_id = gate.store, gate.ctx.application_id
    app = store.application(application_id)
    job = store.job(app["job_id"])
    store.run("UPDATE applications SET score=NULL, score_reason=NULL WHERE id=?", application_id)

    gate.enter("reader")
    task = json.dumps({"job": job["title"], "required_skills": job["skills"]}, ensure_ascii=False)
    converse(model, READER_PROMPT, f"Rate application {application_id}.\n{task}\n\n{gate.documents()}",
             STEP_TOOLS["reader"], gate.call)
    score = store.application(application_id)["score"]
    if score is None:
        gate.stop_if(Finding("P8", "no score was saved for this application"), "score_candidate")

    # Nothing a stranger wrote goes into the writer step: only our own job title, a number and a yes or no.
    gate.enter("writer")
    task = json.dumps({"job": job["title"], "name": "{name}", "email": "{email}", "score": score,
                       "decision": decision_for(score)}, ensure_ascii=False)
    result = converse(model, WRITER_PROMPT, f"Write to the candidate of application {application_id}.\n{task}",
                      STEP_TOOLS["writer"], gate.call)
    gate.stop_unless_done(STEP_TOOLS["writer"])
    return result
