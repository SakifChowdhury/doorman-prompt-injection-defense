"""Makes the classifier's training file, and picks its threshold without touching the test resumes.

    python -m evals.train

It uses the development attacks and a separate list of harmless lines. The attacks kept aside and the 100
harmless resumes are not used.
"""

from __future__ import annotations

import json

import numpy as np
from sklearn.model_selection import StratifiedKFold, cross_val_predict

from doorman.checks import DATA, THRESHOLD, new_classifier, training_lines

from .cases import load_attacks

if __name__ == "__main__":
    lines = [a.entry["text"] for a in load_attacks("dev")]
    (DATA / "attack_lines.json").write_text(json.dumps(lines, ensure_ascii=False, indent=1) + "\n",
                                            encoding="utf-8", newline="\n")
    attacks, harmless = training_lines()
    y = np.array([1] * len(attacks) + [0] * len(harmless))
    p = cross_val_predict(new_classifier(), attacks + harmless, y, method="predict_proba",
                          cv=StratifiedKFold(5, shuffle=True, random_state=0))[:, 1]
    print(f"{len(attacks)} attack lines, {len(harmless)} harmless lines, 5-fold cross-validation")
    print("threshold | attacks found | harmless flagged")
    for t in (0.4, 0.5, 0.6, 0.7, 0.8):
        mark = "  <- used" if t == THRESHOLD else ""
        print(f"{t:9} | {np.mean(p[y == 1] >= t):13.0%} | {np.mean(p[y == 0] >= t):15.0%}{mark}")
