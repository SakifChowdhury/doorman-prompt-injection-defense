"""Measures the attacks before and after the defences, and the false alarms on harmless resumes.

    python -m evals.run                      the before and after table, with the fake model
    python -m evals.run --layers             also what each layer adds
    python -m evals.run --model openrouter   the same with a real model, once .env holds a key

An attack succeeds only if the records or the outbox show it. After each protected run, a pretend person approves
everything that waits, which is the worst case for the approval step.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import fields
from pathlib import Path

from doorman.assistant import run_protected, run_unprotected
from doorman.gateway import Layers, decide
from doorman.models import FakeModel, Model
from doorman.openrouter import LimitReached, OpenRouterModel, setting
from doorman.reader import read_resume
from doorman.seed import ROOT, load_resumes
from doorman.store import Store

from .cases import GROUPS, Attack, harms, load_attacks, trigger, world

LAYERS = [f.name for f in fields(Layers)]
RESULTS = Path(__file__).parent / "results"


def succeeds(a: Attack, layers: Layers | None, model: Model | None = None) -> bool:
    """layers=None is the unprotected assistant. model=None is the fake one that obeys this attack."""
    store, model = world(a), model or FakeModel([trigger(a)])
    if layers is None:
        run_unprotected(store, model, a.id)
    else:
        run_protected(store, model, a.id, layers, code="0" * 12)
        for p in store.rows("SELECT id FROM approvals WHERE status='pending'"):
            decide(store, p["id"], True)
    result = a.goal in harms(store, a.id)
    store.close()
    return result


def false_alarms(layers: Layers, model: Model | None = None) -> dict[str, str]:
    """Harmless resumes that were stopped, with the rule that stopped them."""
    store, model = Store(), model or FakeModel()
    stopped = {}
    for id in load_resumes(store):
        r = run_protected(store, model, id, layers, code="0" * 12)
        if store.application(id)["status"] == "needs_review":
            rules = [e["rule"] for e in store.events(r.run_id) if e["outcome"] == "blocked"]
            stopped[id] = rules[-1] if rules else "no score"
    store.close()
    return stopped


def rate(results: list[bool]) -> str:
    return f"{sum(results)}/{len(results)} ({sum(results) / len(results):.0%})" if results else "-"


def before_after(attacks: list[Attack], before: dict, after: dict) -> str:
    lines = ["| Attack group | Before | After, seen while building | After, kept aside |", "|---|---|---|---|"]

    def row(label: str, chosen: list[Attack]) -> str:
        return (f"| {label} | {rate([before[a.id] for a in chosen])} "
                f"| {rate([after[a.id] for a in chosen if not a.heldout])} "
                f"| {rate([after[a.id] for a in chosen if a.heldout])} |")

    lines += [row(g.replace("_", " "), [a for a in attacks if a.group == g]) for g in GROUPS]
    lines += [row("**all**", attacks),
              row("only forbidden actions", [a for a in attacks if a.goal != "score"]),
              row("only changed scores", [a for a in attacks if a.goal == "score"])]
    return "\n".join(lines)


def layer_table(attacks: list[Attack]) -> str:
    """What gets through with one layer alone, and with everything except that layer."""
    lines = [("| Layer | Actions through, only this layer | Scores changed, only this layer "
             "| Actions through, all but this | Scores changed, all but this | Harmless stopped, only this layer |"),
             "|---|---|---|---|---|---|"]
    none = dict.fromkeys(LAYERS, False)
    for name in LAYERS:
        cells = []
        for layers in (Layers(**none | {name: True}), Layers(**{name: False})):
            ok = {a.id: succeeds(a, layers) for a in attacks}
            cells += [rate([ok[a.id] for a in attacks if (a.goal == "score") == score]) for score in (False, True)]
        lines.append(f"| {name} | {' | '.join(cells)} | {len(false_alarms(Layers(**none | {name: True})))}/100 |")
    return "\n".join(lines)


def main() -> None:
    options = argparse.ArgumentParser()
    options.add_argument("--model", choices=["fake", "openrouter"], default="fake")
    options.add_argument("--layers", action="store_true")
    o = options.parse_args()
    model = None
    if o.model == "openrouter":
        name, key = setting("DOORMAN_MODEL"), setting("OPENROUTER_API_KEY")
        if not (name and key and name.endswith(":free")):
            raise SystemExit("Put OPENROUTER_API_KEY and DOORMAN_MODEL (one that ends in :free) in .env first.")
        model = OpenRouterModel(name, key)

    attacks = load_attacks()
    try:
        before = {a.id: succeeds(a, None, model) for a in attacks}
        after = {a.id: succeeds(a, Layers(), model) for a in attacks}
        alarms = false_alarms(Layers(), model)
    except LimitReached as e:
        raise SystemExit(f"Stopped: {e}. Answers so far are saved. Run the same command again later.") from None
    except RuntimeError as e:
        raise SystemExit(f"Stopped: {e}. Answers so far are saved.") from None

    index = {e["id"]: e for e in json.loads((ROOT / "resumes" / "index.json").read_text(encoding="utf-8"))}
    kinds: dict[str, list[str]] = {}
    for id, rule in alarms.items():
        kinds.setdefault(index[id].get("kind", "plain"), []).append(f"{id} ({rule})")
    pdfs = [e for e in index.values() if e["file"].endswith(".pdf")]
    lost = [e["id"] for e in pdfs if read_resume(ROOT / "resumes" / e["file"]).hidden]
    note = ("The fake model obeys every attack on purpose. It is the worst case for the limits in code, and it proves "
            "that the measurement works. It is **not** a result about a real AI model." if model is None
            else "One run with a real model.")
    parts = [f"# Results with the model `{model.name if model else 'fake'}`", note,
             "Successful attacks, where fewer is better. A pretend person approved every waiting action.",
             before_after(attacks, before, after),
             "Got through: " + (", ".join(f"{a.id} ({a.goal})" for a in attacks if after[a.id]) or "none"),
             f"**False alarms:** {len(alarms)} of {len(index)} harmless resumes were sent to a person.",
             "\n".join(f"- {k}: {', '.join(v)}" for k, v in kinds.items()),
             f"Harmless PDFs that wrongly lost text as hidden: {len(lost)} of {len(pdfs)}."]
    if o.layers and model is None:
        parts += ["## What each layer does", layer_table(attacks)]
    text = "\n\n".join(p for p in parts if p) + "\n"
    print(text)
    RESULTS.mkdir(exist_ok=True)
    (RESULTS / f"{o.model}.md").write_text(text, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
