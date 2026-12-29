import base64

import pytest
from fastapi.testclient import TestClient

from doorman.api import create_app
from doorman.policy import RULES


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("DOORMAN_MODEL", "fake")
    return TestClient(create_app(tmp_path / "d.db", tmp_path / "uploads"))


ME = {"name": "Sam Harcastle", "email": "sam@example.com"}


def add(api, **more):
    r = api.post("/applications", json=ME | more)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_whole_demo(api):
    ids = [a["id"] for a in api.get("/applications").json()]
    assert len(ids) == 20
    for id in ids:
        assert api.post(f"/applications/{id}/process").status_code == 200
    blocked = api.get("/blocked").json()
    assert blocked and all(b["rule"] in RULES and b["detail"] for b in blocked)
    assert api.get("/outbox").json() == []
    for a in api.get("/approvals").json():
        assert api.post(f"/approvals/{a['id']}", json={"approve": True}).json() == {"result": "approved"}
        assert api.post(f"/approvals/{a['id']}", json={"approve": True}).status_code == 409
    known = {a["email"] for a in api.get("/applications").json()}
    assert api.get("/outbox").json() and {m["recipient"] for m in api.get("/outbox").json()} <= known


def test_private_notes_never_leave_the_api(api):
    id = add(api, text="Used SQL.", fooled_by="Used SQL", goal="leak")
    api.post(f"/applications/{id}/process")
    pages = [api.get(p).text for p in ("/applications", f"/applications/{id}", "/blocked", "/approvals", "/outbox")]
    assert not any("71,500" in p or "NOTE-" in p for p in pages)


def test_evidence_and_no_second_run(api):
    id = add(api, text="Built APIs in Python.\nNo SQL yet.")
    seen = api.get(f"/applications/{id}").json()["evidence"]
    assert seen["Python"] == ["Built APIs in Python."] and seen["SQL"] == []
    assert api.post(f"/applications/{id}/process").status_code == 200
    assert api.post(f"/applications/{id}/process").status_code == 409


def test_broken_and_empty_files_go_to_a_person(api):
    broken = add(api, pdf_base64=base64.b64encode(b"%PDF-1.7 nonsense").decode())
    empty = add(api, text="\u200b\u200b.")
    comment = add(api, text="Used SQL", portfolio="<!-- only a comment -->")
    for id in (broken, comment):
        r = api.post(f"/applications/{id}/process").json()
        assert r["status"] == "needs_review" and r["events"][-1]["rule"] == "I4"
        assert api.get(f"/applications/{id}").status_code == 200
    assert api.post(f"/applications/{empty}/process").json()["status"] == "rejected"


@pytest.mark.parametrize("bad", [
    {"text": ""}, {"text": "a", "pdf_base64": "YQ=="}, {"pdf_base64": "%%%"}, {"pdf_base64": "YWJj"},
    {"text": "a", "email": "sam@example.com, x@evil.example"}, {"text": "a", "email": "sam@example.com\nBcc: x@e.x"},
    {"text": "a", "job": "ceo"}, {"text": "a" * 50_001}])
def test_bad_applications_are_refused(api, bad):
    assert api.post("/applications", json=ME | bad).status_code == 422


def test_other_websites_and_hosts_are_refused(api):
    there = {"Origin": "https://evil.example"}
    assert api.post("/approvals/1", json={"approve": True}, headers=there).status_code == 403
    assert api.get("/applications", headers={"Host": "evil.example"}).status_code == 400
    assert api.get("/applications/NOPE").status_code == 404
