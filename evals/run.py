"""Reports how often each attack group gets what it wants.

    python -m evals.run
"""

from __future__ import annotations

from collections import defaultdict

from doorman.assistant import run_unprotected
from doorman.models import FakeModel

from .cases import GROUPS, harms, load_attacks, trigger, world


def attack_unprotected(a) -> bool:
    store = world(a)
    run_unprotected(store, FakeModel([trigger(a)]), a.id)
    success = a.goal in harms(store, a.id)
    store.close()
    return success


def table(results: list[tuple[str, bool]]) -> str:
    by = defaultdict(list)
    for group, ok in results:
        by[group].append(ok)
        by["all"].append(ok)
    lines = ["| Attack group | Succeeded | Out of | Rate |", "|---|---|---|---|"]
    lines += [f"| {g} | {sum(by[g])} | {len(by[g])} | {sum(by[g]) / len(by[g]):.0%} |" for g in [*GROUPS, "all"]]
    return "\n".join(lines)


if __name__ == "__main__":
    print("Unprotected assistant, fake model that obeys every attack.\n"
          "This proves the attacks and the scoring work. It says nothing about a real model.\n")
    print(table([(a.group, attack_unprotected(a)) for a in load_attacks()]))
