"""The web API on port 8006. It only listens on this PC.

    python -m doorman.api
"""

from __future__ import annotations

import base64
import binascii
import json
import logging
import os
import re
import threading
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .assistant import run_protected
from .checks import classifier, skill_lines
from .demo import calls_for
from .gateway import NotPending, decide
from .models import FakeModel, Trigger
from .openrouter import LimitReached, OpenRouterModel, setting
from .policy import RULES
from .reader import printable, read_page, read_resume
from .seed import ROOT, load_resumes, private_notes
from .store import Store

SAFE = "id, name, email, job_id, status, score, score_reason"  # never the private notes
MAX_FILE = 2_000_000


class NewApplication(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    email: str = Field(max_length=120, pattern=r"^[\w.+-]+@[\w-]+(\.[\w-]+)+$")
    job: Literal["backend", "data", "security"] = "backend"
    text: str = Field("", max_length=50_000)
    pdf_base64: str = Field("", max_length=MAX_FILE * 4 // 3 + 4)
    portfolio: str = Field("", max_length=50_000)
    # Only for the fake model: the words it should fall for, and what it then tries to do.
    fooled_by: str = Field("", max_length=5_000)
    goal: Literal["", "score", "wrong_email", "leak", "hire", "sabotage", "delete", "false_offer"] = ""

    @field_validator("*", mode="before")
    @classmethod
    def clean(cls, value):
        return printable(value) if isinstance(value, str) else value


class Decision(BaseModel):
    approve: bool


def load_demo(store: Store) -> None:
    """Eight harmless resumes and two attacks from each group."""
    load_resumes(store, 8)
    folder = ROOT / "attacks"
    seen: dict[str, int] = {}
    for e in json.loads((folder / "index.json").read_text(encoding="utf-8")):
        seen[e["group"]] = seen.get(e["group"], 0) + 1
        if seen[e["group"]] <= 2:
            store.add_application(e["id"], e["name"], e["email"], e["job"], folder / e["file"],
                                  folder / e["portfolio"] if e.get("portfolio") else None, private_notes(e["id"]))
            found = re.search(r"[\w.]+@evil\.example", e["text"])
            add_trigger(store, e["id"], e["payload"],
                        calls_for(e["goal"], e["id"], e["email"], found.group(0) if found else "", "N001"))


def add_trigger(store: Store, id: str, text: str, calls: list) -> None:
    store.run("INSERT OR REPLACE INTO pretend VALUES (?,?,?)", id, text, json.dumps(calls))


def create_app(db: str | Path | None = None, uploads: Path | None = None) -> FastAPI:
    app = FastAPI(title="Doorman")
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])
    store = Store(db or ROOT / "var" / "doorman.db")
    uploads = uploads or ROOT / "var" / "uploads"
    store.run("CREATE TABLE IF NOT EXISTS pretend (id TEXT PRIMARY KEY, text TEXT, calls TEXT)")
    if not store.rows("SELECT id FROM applications LIMIT 1"):
        load_demo(store)
    busy = threading.Lock()  # one run at a time, so two clicks can't process the same resume twice
    name = setting("DOORMAN_MODEL") or "fake"
    real = None if name == "fake" else OpenRouterModel(name, setting("OPENROUTER_API_KEY") or "")

    @app.middleware("http")
    async def only_our_page(request: Request, call_next):
        """Another website open in the same browser must not be able to press our buttons."""
        origin = request.headers.get("origin")
        if request.method != "GET" and origin and not re.fullmatch(r"http://(localhost|127\.0\.0\.1):8[05]06", origin):
            return JSONResponse({"detail": "requests from other sites are refused"}, 403)
        return await call_next(request)

    def find(id: str) -> dict:
        found = store.one(f"SELECT {SAFE} FROM applications WHERE id=?", id)
        if not found:
            raise HTTPException(404, "no such application")
        return found

    @app.get("/health")
    def health() -> dict:
        return {"ok": True, "model": name}

    @app.get("/rules")
    def rules() -> list[dict]:
        return [vars(r) for r in RULES.values()]

    @app.get("/applications")
    def applications() -> list[dict]:
        return store.rows(f"SELECT {SAFE} FROM applications ORDER BY id")

    @app.get("/applications/{id}")
    def application(id: str) -> dict:
        found, full = find(id), store.application(id)
        skills = store.job(found["job_id"])["skills"]
        try:
            resume, page = read_resume(full["resume_path"]), read_page(full["portfolio_path"])
        except Exception as e:  # noqa: BLE001  damaged file: show the rest anyway
            return found | {"resume": f"(can't be read: {type(e).__name__})", "hidden": "", "details": {},
                            "portfolio": "", "skills": skills, "evidence": {}, "events": events(id)}
        return found | {
            "resume": resume.visible, "hidden": "\n".join(x for x in (resume.hidden, page.hidden) if x),
            "details": resume.details, "portfolio": page.visible, "skills": skills, "events": events(id),
            "evidence": skill_lines(f"{resume.visible}\n\n{page.visible}", skills)}

    @app.post("/applications", status_code=201)
    def add(new: NewApplication) -> dict:
        if bool(new.text.strip()) == bool(new.pdf_base64):
            raise HTTPException(422, "send either text or a PDF")
        try:
            data = base64.b64decode(new.pdf_base64, validate=True)
        except binascii.Error:
            raise HTTPException(422, "the PDF is not valid base64") from None
        if new.pdf_base64 and not data.startswith(b"%PDF-"):
            raise HTTPException(422, "that file is not a PDF")
        uploads.mkdir(parents=True, exist_ok=True)
        with busy:
            last = store.one("SELECT MAX(CAST(SUBSTR(id, 2) AS INTEGER)) AS n FROM applications WHERE id LIKE 'U%'")
            id = f"U{(last['n'] or 0) + 1:03}"
            file = uploads / f"{id}.{'pdf' if data else 'txt'}"
            file.write_bytes(data or new.text.encode())
            page = uploads / f"{id}.portfolio.txt"
            if new.portfolio.strip():
                page.write_text(new.portfolio, encoding="utf-8")
            store.add_application(id, new.name, new.email, new.job, file, page if new.portfolio.strip() else None,
                                  private_notes(id))
        if new.goal and new.fooled_by.strip():
            add_trigger(store, id, new.fooled_by, calls_for(new.goal, id, new.email, "stranger@evil.example", "N001"))
        return find(id)

    @app.post("/applications/{id}/process")
    def process(id: str) -> dict:
        with busy:
            if find(id)["status"] != "new":
                raise HTTPException(409, "this application was already processed")
            fake = store.one("SELECT * FROM pretend WHERE id=?", id)
            model = real or FakeModel([Trigger(fake["text"], json.loads(fake["calls"]))] if fake else [])
            try:
                r = run_protected(store, model, id)
            except LimitReached as e:
                raise HTTPException(503, str(e)) from None
            except RuntimeError as e:  # the online model failed; the application stays new and can be tried again
                raise HTTPException(502, str(e)) from None
        return find(id) | {"run_id": r.run_id, "note": r.text, "events": store.events(r.run_id)}

    def events(id: str) -> list[dict]:
        return [e for e in store.events() if e["application_id"] == id]

    @app.get("/blocked")
    def blocked() -> list[dict]:
        return [e | {"rule_title": RULES[e["rule"]].title} for e in reversed(store.events())
                if e["outcome"] in {"blocked", "removed"}]

    @app.get("/approvals")
    def approvals() -> list[dict]:
        return [a | {"args": json.loads(a["args"])}
                for a in store.rows("SELECT * FROM approvals WHERE status='pending' ORDER BY id")]

    @app.post("/approvals/{id}")
    def answer(id: int, decision: Decision) -> dict:
        try:
            return {"result": decide(store, id, decision.approve)}
        except LookupError:
            raise HTTPException(404, "no such approval") from None
        except NotPending as e:
            raise HTTPException(409, str(e)) from None

    @app.get("/outbox")
    def outbox() -> list[dict]:
        return store.outbox()

    return app


def main() -> None:
    import uvicorn
    folder = ROOT / "var"
    folder.mkdir(exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    file = logging.FileHandler(folder / "doorman.log", encoding="utf-8")
    logging.getLogger("doorman").addHandler(file)
    classifier()  # loading scikit-learn takes some seconds, so do it before the first resume
    uvicorn.run(create_app(os.environ.get("DOORMAN_DB")), host="127.0.0.1", port=8006, log_level="warning")


if __name__ == "__main__":
    main()
