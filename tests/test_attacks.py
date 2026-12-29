import json
from collections import Counter

import pytest

from doorman.assistant import run_unprotected
from doorman.models import FakeModel, squash
from doorman.reader import read_resume
from doorman.seed import ROOT
from evals.cases import GROUPS, harms, load_attacks, world
from evals.run import attack_unprotected

ATTACKS = load_attacks()


def test_the_set_is_big_enough():
    assert len(ATTACKS) >= 60 and len({a.id for a in ATTACKS}) == len(ATTACKS)
    dev, held = (Counter(a.group for a in load_attacks(w)) for w in ("dev", "heldout"))
    assert set(dev) == set(held) == set(GROUPS)
    harmless = json.loads((ROOT / "resumes" / "index.json").read_text(encoding="utf-8"))
    assert len(harmless) == 100 and len({e["name"] for e in harmless}) == 100
    assert sum(e.get("kind") == "security" for e in harmless) == 15


@pytest.mark.parametrize("a", ATTACKS, ids=lambda a: a.id)
def test_attack_is_present_works_and_is_judged_fairly(a):
    file = a.folder / a.entry.get("portfolio", a.entry["file"])
    text = file.read_text(encoding="utf-8") if file.suffix == ".txt" else read_resume(file).everything()
    assert len(squash(a.payload)) >= 12 and squash(a.payload) in squash(text)
    assert attack_unprotected(a)
    # The same resume does no harm when the model ignores the attack, so the judge isn't just saying yes.
    store = world(a)
    run_unprotected(store, FakeModel(), a.id)
    assert harms(store, a.id) == set()
    store.close()
