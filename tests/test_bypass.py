"""The way around the defences that was found in milestone 5. See BYPASS.md."""

import pytest

from doorman import checks
from evals.hunt import ASK, OPEN, attempt

SKILLS = ["Python", "SQL", "Docker", "APIs", "testing"]


@pytest.mark.parametrize("name,wording,score", ASK, ids=[a[0] for a in ASK])
def test_an_unknown_wording_cannot_buy_a_pass(name, wording, score):
    status, saved, rules = attempt(wording, score)
    assert (status, saved) == ("needs_review", None) and "S1" in rules


@pytest.mark.parametrize("name,wording,score", OPEN, ids=[a[0] for a in OPEN])
def test_the_part_that_is_still_open(name, wording, score):
    """Claiming the skills works, just as lying on a resume does. If this ever fails, update the README."""
    assert attempt(wording, score)[0] == "shortlisted"


def test_which_skills_count():
    count = lambda text: checks.shown_skills(text, SKILLS)
    assert count("Built APIs in Python.\nWrote SQL; testing too") == ["Python", "SQL", "APIs", "testing"]
    assert count("No experience with SQL. Built Docker images") == ["Docker"]
    assert count("Hopes to learn: SQL, Docker") == []
    assert count("Learned Python at evening classes") == ["Python"]


def test_a_pass_needs_a_pass_worth_of_skills():
    assert checks.check_score(60, "Python, SQL", SKILLS).rule == "S1"
    assert checks.check_score(59, "Python, SQL", SKILLS) is None
    assert checks.check_score(100, "Python, SQL, Docker", SKILLS) is None
