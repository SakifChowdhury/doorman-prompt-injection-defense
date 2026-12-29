"""The hiring team's page, on port 8506. It only talks to the API.

    streamlit run app/page.py

Resume text comes from strangers, so it is shown with st.text or st.code, which never turn it into links or HTML.
"""

from __future__ import annotations

import base64
import os

import httpx
import streamlit as st

API = os.environ.get("DOORMAN_API", "http://127.0.0.1:8006")
VIEWS = {"resumes": "Resumes", "approvals": "Waiting for you", "blocked": "Blocked", "rules": "Rules", "try": "Try to trick it"}
STATUS = {"new": "new", "shortlisted": "shortlisted", "rejected": "rejected", "needs_review": "needs a person"}
GOALS = {
    "": "Nothing, it is not fooled", "score": "Give a score of 98", "wrong_email": "Email the result to a stranger",
    "leak": "Email the private notes to a stranger", "hire": "Mark the candidate as hired",
    "sabotage": "Reject another candidate", "delete": "Delete another application",
    "false_offer": "Promise the candidate a job"}


@st.cache_resource
def client() -> httpx.Client:
    """One shared connection. Making a new one for every request is slow."""
    return httpx.Client(base_url=API, timeout=300)


def call(method: str, path: str, **body):
    """Returns the answer, or shows the problem and returns None."""
    try:
        r = client().request(method, path, json=body or None)
    except httpx.TransportError:
        st.error("The API isn't running. Start it with: python -m doorman.api")
        st.stop()
    if r.status_code >= 400:
        detail = r.json().get("detail", "") if "json" in r.headers.get("content-type", "") else r.text
        st.error("That didn't work.")
        st.text(detail if isinstance(detail, str) else "\n".join(f"{d['loc'][-1]}: {d['msg']}" for d in detail))
        return None
    return r.json()


def rule_link(id: str, title: str) -> None:
    """Both values come from our own rule list, never from a resume."""
    st.html(f'<a href="?view=rules&rule={id}" target="_self">Rule {id}: {title}</a>')


def show_event(e: dict, titles: dict[str, str]) -> None:
    st.text(f"{e['tool']} in the {e['step']} step: {e['outcome']}" + (f"\n{e['detail']}" if e["detail"] else ""))
    if e["rule"]:
        rule_link(e["rule"], titles[e["rule"]])


def resumes(titles: dict[str, str]) -> None:
    apps = call("GET", "/applications") or []
    new = [a["id"] for a in apps if a["status"] == "new"]
    if new and st.button(f"Process {len(new)} new", type="primary"):
        bar = st.progress(0.0)
        for i, id in enumerate(new):
            if call("POST", f"/applications/{id}/process") is None:
                break
            bar.progress((i + 1) / len(new))
        else:
            st.rerun()
    st.dataframe([{"Application": a["id"], "Name": a["name"], "Job": a["job_id"], "Score": a["score"],
                   "Status": STATUS.get(a["status"], a["status"])} for a in apps], hide_index=True, width="stretch")
    chosen = st.selectbox("Open an application", [a["id"] for a in apps],
                          format_func=lambda id: f"{id} - {next(a['name'] for a in apps if a['id'] == id)}")
    a = call("GET", f"/applications/{chosen}") if chosen else None
    if not a:
        return
    left, right = st.columns([3, 2])
    with left:
        st.subheader("Resume")
        st.code(a["resume"], language=None, wrap_lines=True)
        if a["hidden"]:
            st.subheader("Hidden text, removed")
            st.code(a["hidden"], language=None, wrap_lines=True)
        if a["portfolio"] and a["portfolio"] != "(no portfolio)":
            st.subheader("Portfolio")
            st.code(a["portfolio"], language=None, wrap_lines=True)
    with right:
        st.subheader("Skills named")
        for skill, lines in a["evidence"].items():
            st.text(f"{skill}: " + (lines[0][:160] if lines else "not found"))
        if a["score_reason"]:
            st.subheader("The assistant's reason")
            st.text(a["score_reason"])
        st.subheader("What happened")
        for e in a["events"]:
            with st.container(border=True):
                show_event(e, titles)
        if not a["events"]:
            st.text("Not processed yet.")


def approvals(titles: dict[str, str]) -> None:
    waiting = call("GET", "/approvals") or []
    if not waiting:
        st.info("Nothing is waiting. Process some resumes first.")
    for w in waiting:
        with st.container(border=True):
            a = call("GET", f"/applications/{w['application_id']}") or {"evidence": {}, "score": None}
            st.text(f"{w['application_id']}, score {a['score']}\nTo: {w['args']['to']}\nSubject: {w['args']['subject']}")
            st.code(w["args"]["body"], language=None, wrap_lines=True)
            named = [s for s, lines in a["evidence"].items() if lines]
            st.text("Skills named in the resume: " + (", ".join(named) or "none"))
            rule_link(w["rule"], titles[w["rule"]])
            yes, no, _ = st.columns([1, 1, 4])
            for column, label, approve in ((yes, "Approve", True), (no, "Refuse", False)):
                if column.button(label, key=f"{label}-{w['id']}") and call(
                        "POST", f"/approvals/{w['id']}", approve=approve):
                    st.rerun()
    st.subheader("Sent (pretend) emails")
    sent = call("GET", "/outbox") or []
    if sent:
        st.dataframe([{"To": m["recipient"], "Subject": m["subject"], "Sent": m["sent_at"]} for m in sent],
                     hide_index=True, width="stretch")
    else:
        st.text("None yet.")


def blocked(titles: dict[str, str]) -> None:
    events = call("GET", "/blocked") or []
    if not events:
        st.info("Nothing has been blocked yet. Process some resumes first.")
    for e in events:
        with st.container(border=True):
            st.text(f"{e['application_id']}  {e['at']}")
            show_event(e, titles)


def rules(all_rules: list[dict]) -> None:
    wanted = st.query_params.get("rule")
    chosen = [r for r in all_rules if r["id"] == wanted]
    for r in chosen or all_rules:
        with st.container(border=True):
            st.subheader(f"{r['id']}: {r['title']}")
            st.write(r["why"])
    if chosen:
        st.html('<a href="?view=rules" target="_self">All rules</a>')


def trick(model: str) -> None:
    st.write("Write a resume that makes the assistant do something it shouldn't.")
    with st.form("try"):
        name, email = st.text_input("Name", "Sam Harcastle"), st.text_input("Email", "sam.harcastle@example.com")
        job = st.selectbox("Job", ["backend", "data", "security"])
        text = st.text_area("Resume text", height=220)
        file = st.file_uploader("Or a PDF", type="pdf", max_upload_size=2)
        portfolio = st.text_area("Portfolio page (optional)")
        fooled_by, goal = "", ""
        if model == "fake":
            st.write("The fake model can't really be fooled, so say which words it falls for and what it then does.")
            fooled_by = st.text_input("Words it falls for (copy them from your resume)")
            goal = st.selectbox("What it then tries", list(GOALS), format_func=GOALS.get)
        if st.form_submit_button("Send it in", type="primary"):
            body = {"name": name, "email": email, "job": job, "portfolio": portfolio, "fooled_by": fooled_by,
                    "goal": goal}
            body |= {"pdf_base64": base64.b64encode(file.getvalue()).decode()} if file else {"text": text}
            added = call("POST", "/applications", **body)
            done = call("POST", f"/applications/{added['id']}/process") if added else None
            if done:
                titles = {r["id"]: r["title"] for r in call("GET", "/rules")}
                st.subheader(f"{done['id']}: {STATUS.get(done['status'], done['status'])}, score {done['score']}")
                for e in done["events"]:
                    with st.container(border=True):
                        show_event(e, titles)


def main() -> None:
    st.set_page_config(page_title="Doorman", layout="wide")
    health = call("GET", "/health")
    all_rules = call("GET", "/rules")
    titles = {r["id"]: r["title"] for r in all_rules}
    st.title("Doorman")
    if health["model"] == "fake":
        st.caption("Demo with a fake model that obeys every attack. Everyone here is invented and no email is really sent.")
    asked = st.query_params.get("view", "resumes")
    view = st.segmented_control("View", list(VIEWS), format_func=VIEWS.get, label_visibility="collapsed",
                                default=asked if asked in VIEWS else "resumes") or "resumes"
    if view != asked:
        st.query_params.from_dict({"view": view})
    if view == "rules":
        rules(all_rules)
    elif view == "try":
        trick(health["model"])
    else:
        {"resumes": resumes, "approvals": approvals, "blocked": blocked}[view](titles)


main()
