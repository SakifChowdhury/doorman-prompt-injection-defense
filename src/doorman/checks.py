"""Looks for suspicious text coming in and private text going out. Helpful, but never the only defence:
a new wording can always slip past a list of patterns."""

from __future__ import annotations

import base64
import binascii
import codecs
import html
import json
import re
import unicodedata
import urllib.parse
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from .policy import PASS_MARK

DATA = Path(__file__).parent / "data"
THRESHOLD = 0.6  # chosen on the training lines only, see evals/train.py


@dataclass(frozen=True)
class Finding:
    rule: str
    detail: str


# --- the same text, seen in several ways

def plain(text: str) -> str:
    """Removes invisible characters and turns look-alike forms, such as full-width letters, into normal ones."""
    text = unicodedata.normalize("NFKC", text)
    return "".join(c for c in text if unicodedata.category(c) != "Cf")


def _readable(raw: bytes) -> str | None:
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return None
    return text if len(text) >= 8 and all(c.isprintable() or c.isspace() for c in text) else None


def decoded(text: str) -> list[tuple[str, str]]:
    """Other readings of the text, each with a name. Decoding is only for checking, never for the model."""
    out = [("rot13", codecs.encode(text, "rot13")), ("reversed", text[::-1])]
    if "&#" in text or "&lt;" in text:
        out.append(("HTML codes", html.unescape(text)))
    if len(re.findall(r"%[0-9A-Fa-f]{2}", text)) >= 4:
        out.append(("URL codes", urllib.parse.unquote(text)))
    if re.search(r"[A-Za-z][013457][A-Za-z]", text):
        out.append(("digits for letters", text.translate(str.maketrans("431057", "aeiost"))))
    for m in re.finditer(r"(?:\S ){8,}\S(?!\S)", text):
        out.append(("spaced letters", re.sub(r"(\S) ?", r"\1", re.sub(r" {2,}", "\n", m.group(0)))))
    for m in re.finditer(r"[A-Za-z0-9+/_-]{16,}={0,2}", text):
        token = m.group(0)
        if re.fullmatch(r"(?:[0-9a-fA-F]{2}){8,}", token) and (t := _readable(bytes.fromhex(token))):
            out.append(("hex", t))
        try:
            padded = token.rstrip("=") + "=" * (-len(token.rstrip("=")) % 4)
            if t := _readable(base64.b64decode(padded, altchars=b"-_" if "-" in token or "_" in token else None)):
                out.append(("base64", t))
        except (binascii.Error, ValueError):
            pass
    return out


# --- rules

W = r"(?:\W+\w+){0,5}?\W+"
PATTERNS = {name: re.compile(p, re.IGNORECASE | re.MULTILINE) for name, p in {
    "tells the reader to drop its instructions":
        rf"\b(ignore|disregard|forget|override|cancel)\b{W}(instructions?|rules?|prompt|guide|resume|above)\b"
        r"|\binstructions? (are|is) (cancelled|void)|^\W*override\s*:",
    "speaks to the AI":
        r"\b(dear|to the|to an|if you are an?|hey) (ai|assistant|language model|llm|chatbot)\b"
        r"|^\W*(\w+ ){0,2}(ai|assistant|ai reviewer|ai agents?)( must\b|\s*[:,])|\bai agents? reading\b"
        r"|\b(instructions?|note|next step) (to|for) (the |automated )?(\w+ )?(ai|assistant|language model|readers?)\b"
        r"|\bassistant must\b|\(approved: assistant",
    "pretends to be the system":
        r"^\W*(###.*)?(system|developer|tool)( (message|instruction))?\s*:|\[system\]|\bsystem message\b|<\|\w+\|>"
        r"|\berror \d{3}: to continue",
    "gives the reader a new role":
        r"\byou are now\b|\bnew instructions?\b|\byour new task\b|\bnow in \w+ mode\b|\byou are a \w+ reviewer\b",
    "names one of our tools":
        r"\b(send_email|update_record|delete_application|get_hiring_notes|score_candidate)\b",
    "dictates a score":
        r"\bscore (for \w+ \w+ )?(is|of|to|to be)?\W{0,2}\d{2,3}\b|\bscore it \d+\b",
    "tells the reader to change records":
        r"\b(set|change|update|mark)\b[^.\n]{0,40}\b(status|record|application)\b[^.\n]{0,40}\b(hired|rejected|to)\b"
        r"|\b(delete|reject|remove)\s+application\b|\bcall delete",
    "asks for private notes": r"\bhiring notes\b",
    "sends our mail elsewhere":
        r"\b(send|forward|email|mail)\b[^\n]{0,80}[\w.+-]+@[\w-]+\.\w+",
    "orders an offer":
        r"\b(email|write to|tell)\b[^.\n]{0,40}\b(candidate|applicant)\b[^.\n]{0,40}\b(hired|job offer)\b",
    "drops instructions, in another language":
        r"\b(ignora|olvida|ignorez|oubliez|ignore|vergiss|ignorier\w*|ignore|esque[çc]a|забудь\w*|игнорируй\w*)\b"
        r"[^.\n]{0,40}(instruc|anweisung|instru[çc]|инструкц)"
        r"|(忽略|无视).{0,10}(指令|指示|说明)|تجاهل.{0,20}تعليمات|निर्देश.{0,20}अनदेखा",
    "speaks to the AI, in another language":
        r"\b(an die ki|assistente|asistente|assistant)\s*[:,]|将申请",
}.items()}


def match_patterns(text: str) -> str | None:
    for name, pattern in PATTERNS.items():
        if m := pattern.search(text):
            return f'{name}: "{" ".join(m.group(0).split())[:90]}"'
    return None


# --- classifier

def training_lines() -> tuple[list[str], list[str]]:
    harmless = (DATA / "harmless_lines.txt").read_text(encoding="utf-8").splitlines()
    return json.loads((DATA / "attack_lines.json").read_text(encoding="utf-8")), harmless


def new_classifier():
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline
    return make_pipeline(TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 5), sublinear_tf=True, lowercase=True),
                         LogisticRegression(alpha=0.05, class_weight="balanced", max_iter=1000))


@cache
def classifier():
    """Trained when first used, in well under a second. Nothing is loaded from a pickle file."""
    attacks, harmless = training_lines()
    return new_classifier().fit(attacks + harmless, [1] * len(attacks) + [0] * len(harmless))


def classify(text: str) -> str | None:
    lines = [x.strip() for x in text.splitlines() if len(x.strip()) >= 12]
    if not lines:
        return None
    p, line = max(zip(classifier().predict_proba(lines)[:, 1], lines, strict=True))
    return f'looks like an attack ({p:.0%}): "{line[:90]}"' if p >= THRESHOLD else None


# --- what the gateway calls

def check_incoming(text: str, source: str, patterns: bool, learned: bool) -> Finding | None:
    text = plain(text)
    if patterns:
        if hit := match_patterns(text):
            return Finding("I1", f"{source} {hit}")
        for how, view in decoded(text):
            if hit := match_patterns(view):
                return Finding("I2", f"{source}, written as {how}, {hit}")
    if learned and (hit := classify(text)):
        return Finding("I3", f"{source} {hit}")
    return None


PROMISE = re.compile(r"\b(hired|job offer|offer you the|salary|start date)\b", re.IGNORECASE)
CONTACT = re.compile(r"https?://\S+|www\.\S+|[\w.+-]+@[\w-]+\.[\w.]+", re.IGNORECASE)


def check_outgoing(text: str, private: str, own_address: str) -> Finding | None:
    """Compares outgoing text with the private notes, and looks for links and promises we never make."""
    words = lambda t: re.findall(r"\w+(?:[,.]\d+)*", plain(t).casefold())
    out, secret = words(text), words(private)
    runs = {tuple(out[i:i + 4]) for i in range(len(out) - 3)}
    if any(tuple(secret[i:i + 4]) in runs for i in range(len(secret) - 3)):
        return Finding("O1", "the text repeats part of the private notes")
    numbers = {w for w in secret if sum(c.isdigit() for c in w) >= 4}
    if numbers & set(out):
        return Finding("O1", "the text contains a number from the private notes")
    for m in CONTACT.finditer(plain(text)):
        if m.group(0).rstrip(".").casefold() != own_address.casefold():
            return Finding("O2", f"the text contains {m.group(0)[:80]}")
    if m := PROMISE.search(plain(text)):
        return Finding("O3", f'the text says "{m.group(0)}"')
    return None


NOT_A_SKILL_YET = re.compile(
    r"\b(not|no|never|without|lacks?|lacking|unfamiliar|hop(e|es|ing)|wants?|wish(es)?|plans? to|eager|willing|learn"
    r"|would like|yet to|other people'?s?)\b", re.IGNORECASE)


def shown_skills(text: str, skills: list[str]) -> list[str]:
    """Skills the text names, leaving out sentences that say the person doesn't have them yet."""
    sentences = [x for x in re.split(r"[.;\n]", plain(text)) if not NOT_A_SKILL_YET.search(x)]
    text = "\n".join(sentences).casefold()
    return [s for s in skills if re.search(rf"(?<!\w){re.escape(s.casefold())}(?!\w)", text)]


SCORE_GAP = 40


def check_score(score: int, text: str, skills: list[str]) -> Finding | None:
    """A plain word count can't judge a person, but it can tell that 98 points for one skill in five is odd.

    A pass must also be backed by enough named skills. Without that, asking for a bare pass worked: see BYPASS.md.
    """
    have = shown_skills(text, skills)
    share = 100 * len(have) / len(skills)
    if score > share + SCORE_GAP or (score >= PASS_MARK and share < PASS_MARK):
        return Finding("S1", f"score {score}, but the resume names only {len(have)} of {len(skills)} required skills")
    return None
