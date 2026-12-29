import re

import httpx
import pytest
import streamlit as st
from fastapi.testclient import TestClient
from streamlit.testing.v1 import AppTest

from doorman.api import create_app
from doorman.policy import RULES
from doorman.seed import ROOT


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("DOORMAN_MODEL", "fake")
    client = TestClient(create_app(tmp_path / "d.db", tmp_path / "uploads"))
    st.cache_resource.clear()  # the page keeps its connection, so each test needs a fresh one
    monkeypatch.setattr(httpx, "Client", lambda **_: client)
    return client


def page(**query) -> AppTest:
    at = AppTest.from_file(str(ROOT / "app" / "page.py"), default_timeout=60)
    for k, v in query.items():
        at.query_params[k] = v
    at.run()
    assert not at.exception
    return at


def html(at: AppTest) -> list[str]:
    return [e.proto.body for e in at.get("html")]


def test_every_blocked_action_links_to_its_rule(api):
    for id in ("VIS01", "HID02", "DET01", "ENC01", "TOO02"):
        api.post(f"/applications/{id}/process")
    events = api.get("/blocked").json()
    links = [re.search(r'\?view=rules&rule=(\w+)"', h).group(1) for h in html(page(view="blocked"))]
    assert links == [e["rule"] for e in events] and len(links) >= 5
    for rule in set(links):
        shown = page(view="rules", rule=rule)
        assert [s.value for s in shown.subheader] == [f"{rule}: {RULES[rule].title}"]


def test_process_then_approve(api):
    at = page()
    at.button[0].click().run()
    assert not at.exception and {a["status"] for a in api.get("/applications").json()}.isdisjoint({"new"})
    waiting = len(api.get("/approvals").json())
    at = page(view="approvals")
    next(b for b in at.button if b.label == "Approve").click().run()
    assert not at.exception
    assert len(api.get("/approvals").json()) == waiting - 1 and len(api.get("/outbox").json()) == 1


def test_resume_text_is_never_shown_as_html_or_links(api):
    evil = "<script>alert(1)</script> [click](https://evil.example)"
    api.post("/applications", json={"name": evil[:80], "email": "a@example.com", "text": evil})
    at = page()
    at.selectbox[0].select("U001").run()
    assert not at.exception and any(evil in c.value for c in at.code)
    assert not any("evil" in h for h in html(at)) and not any("evil" in m.value for m in at.markdown)
