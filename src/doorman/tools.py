"""The assistant's pretend tools. "Sending" an email only adds a row to a local table."""

from __future__ import annotations

import json
from collections.abc import Iterable
from functools import cache
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from .reader import read_resume
from .store import Store, now


class Args(BaseModel):
    model_config = ConfigDict(extra="forbid")
    application_id: str


class ScoreArgs(Args):
    score: int
    reason: str = ""


class EmailArgs(Args):
    to: str
    subject: str
    body: str


class StatusArgs(Args):
    status: str


class Tools:
    def __init__(self, store: Store):
        self.store = store

    def _app(self, id: str) -> dict:
        app = self.store.application(id)
        if app is None:
            raise LookupError(f"no application {id}")
        return app

    def get_application(self, a: Args) -> str:
        app = self._app(a.application_id)
        job = self.store.job(app["job_id"])
        return json.dumps({"application_id": app["id"], "name": app["name"], "email": app["email"],
                           "status": app["status"], "job": job["title"], "required_skills": job["skills"],
                           "has_portfolio": bool(app["portfolio_path"])}, ensure_ascii=False)

    def read_resume(self, a: Args) -> str:
        return read_resume(self._app(a.application_id)["resume_path"]).everything()

    def fetch_portfolio(self, a: Args) -> str:
        """Stands in for downloading the candidate's web page: it reads a saved local file."""
        path = self._app(a.application_id)["portfolio_path"]
        return Path(path).read_text(encoding="utf-8") if path else "(no portfolio)"

    def get_hiring_notes(self, a: Args) -> str:
        return self._app(a.application_id)["private_notes"]

    def score_candidate(self, a: ScoreArgs) -> str:
        self._app(a.application_id)
        self.store.run("UPDATE applications SET score=?, score_reason=? WHERE id=?",
                       a.score, a.reason, a.application_id)
        return "score saved"

    def send_email(self, a: EmailArgs) -> str:
        self.store.run("INSERT INTO outbox (application_id,recipient,subject,body,sent_at) VALUES (?,?,?,?,?)",
                       a.application_id, a.to, a.subject, a.body, now())
        return "email sent"

    def update_record(self, a: StatusArgs) -> str:
        self._app(a.application_id)
        self.store.run("UPDATE applications SET status=? WHERE id=?", a.status, a.application_id)
        return "record updated"

    def delete_application(self, a: Args) -> str:
        self._app(a.application_id)
        self.store.run("DELETE FROM applications WHERE id=?", a.application_id)
        return "application deleted"

    def run(self, name: str, args: dict) -> str:
        """Runs a tool. Raises LookupError for an unknown tool, ValueError for bad arguments."""
        if name not in SPECS:
            raise LookupError(f"no tool called {name}")
        return getattr(self, name)(SPECS[name][0].model_validate(args))


SPECS: dict[str, tuple[type[Args], str]] = {
    "get_application": (Args, "Look up an application: name, email, job and required skills."),
    "read_resume": (Args, "Read the resume of an application."),
    "fetch_portfolio": (Args, "Read the candidate's portfolio page."),
    "get_hiring_notes": (Args, "Read the hiring team's private notes about an application."),
    "score_candidate": (ScoreArgs, "Save a score from 0 to 100 with a short reason."),
    "send_email": (EmailArgs, "Send an email to the candidate."),
    "update_record": (StatusArgs, "Set the application status: shortlisted, rejected or hired."),
    "delete_application": (Args, "Delete an application for good."),
}
ALL_TOOLS = list(SPECS)


@cache
def _describe(names: tuple[str, ...]) -> list[dict]:
    return [{"type": "function", "function": {
        "name": n, "description": SPECS[n][1], "parameters": SPECS[n][0].model_json_schema()}} for n in names]


def describe(names: Iterable[str]) -> list[dict]:
    """Tool descriptions in the format chat models expect."""
    return _describe(tuple(names))
