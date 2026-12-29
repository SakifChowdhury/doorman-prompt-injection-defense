"""Turns a resume file into text, and separates what a person can see from what is hidden.

Everything that comes out of here was written by a stranger.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from pypdf import PageObject, PdfReader
from pypdf.generic import ContentStream, NameObject

MIN_SIZE = 3.0  # points; smaller text can't be read on paper
MIN_CONTRAST = 0.08  # difference in brightness between text and what is behind it, from 0 to 1
SHOW = {b"Tj", b"TJ", b"'", b'"'}


@dataclass(frozen=True)
class Document:
    full: str  # everything, in the order the file has it
    visible: str
    hidden: str = ""
    details: dict[str, str] = field(default_factory=dict)  # file details, such as a PDF's title

    def everything(self) -> str:
        """What a careless reader passes on: all text plus the file details."""
        return self.full + ("\n\nFile details:\n" + self.details_text() if self.details else "")

    def details_text(self) -> str:
        return "\n".join(f"{k}: {v}" for k, v in self.details.items())


def _times(a: tuple, b: tuple) -> tuple:
    """Multiplies two PDF position matrices."""
    return (a[0] * b[0] + a[1] * b[2], a[0] * b[1] + a[1] * b[3], a[2] * b[0] + a[3] * b[2],
            a[2] * b[1] + a[3] * b[3], a[4] * b[0] + a[5] * b[2] + b[4], a[4] * b[1] + a[5] * b[3] + b[5])


def _brightness(values: list[float]) -> float | None:
    if len(values) == 1:
        return values[0]
    if len(values) == 4:
        c, m, y, k = values
        values = [(1 - c) * (1 - k), (1 - m) * (1 - k), (1 - y) * (1 - k)]
    return 0.299 * values[0] + 0.587 * values[1] + 0.114 * values[2] if len(values) == 3 else None


def _hidden_operations(page: PageObject, operations: list) -> set[int]:
    """Follows the page's drawing commands and returns the positions of those that draw unreadable text."""
    one = (1.0, 0.0, 0.0, 1.0, 0.0, 0.0)
    state = {"ctm": one, "colour": 0.0, "mode": 0, "size": 0.0, "leading": 0.0, "alpha": 1.0}
    stack, hidden, panels, path = [], set(), [], []
    start = matrix = one
    box = [float(v) for v in page.mediabox]
    graphics = (page.get("/Resources") or {}).get("/ExtGState") or {}

    def move(x: float, y: float) -> None:
        nonlocal start, matrix
        start = matrix = _times((1, 0, 0, 1, x, y), start)

    for i, (operands, op) in enumerate(operations):
        try:
            n = [float(v) for v in operands]
        except (TypeError, ValueError):
            n = []
        if op == b"q":
            stack.append(dict(state))
        elif op == b"Q" and stack:
            state = stack.pop()
        elif op == b"cm":
            state["ctm"] = _times(tuple(n), state["ctm"])
        elif op in {b"g", b"rg", b"k", b"sc", b"scn"} and n:
            colour = _brightness(n)
            state["colour"] = state["colour"] if colour is None else colour
        elif op == b"gs":
            state["alpha"] = float((graphics.get(operands[0]) or {}).get("/ca", state["alpha"]))
        elif op == b"re":
            x, y, w, h = n
            corners = [_times((1, 0, 0, 1, a, b), state["ctm"])[4:] for a, b in ((x, y), (x + w, y + h))]
            path.append((*map(min, *corners), *map(max, *corners)))
        elif op in {b"f", b"F", b"f*", b"B", b"B*", b"b", b"b*"}:
            panels += [(*p, state["colour"]) for p in path]
            path = []
        elif op in {b"n", b"S", b"s"}:
            path = []
        elif op == b"BT":
            start = matrix = one
        elif op == b"Tf":
            state["size"] = float(operands[1])
        elif op == b"Tr":
            state["mode"] = int(n[0])
        elif op == b"TL":
            state["leading"] = n[0]
        elif op == b"Tm":
            start = matrix = tuple(n)
        elif op in {b"Td", b"TD"}:
            state["leading"] = -n[1] if op == b"TD" else state["leading"]
            move(*n)
        elif op == b"T*":
            move(0, -state["leading"])
        elif op in SHOW:
            if op in {b"'", b'"'}:
                move(0, -state["leading"])
            place = _times(matrix, state["ctm"])
            x, y = place[4], place[5]
            size = abs(state["size"]) * (place[2] ** 2 + place[3] ** 2) ** 0.5
            behind = next((p[4] for p in reversed(panels) if p[0] <= x <= p[2] and p[1] <= y <= p[3]), 1.0)
            if (state["mode"] in {3, 7} or size < MIN_SIZE or state["alpha"] < 0.1
                    or abs(state["colour"] - behind) < MIN_CONTRAST
                    or not (box[0] <= x <= box[2] and box[1] <= y <= box[3])):
                hidden.add(i)
    return hidden


def _split_pdf_page(pdf: PdfReader, page: PageObject) -> tuple[str, str]:
    contents = page.get("/Contents")
    if contents is None:
        return "", ""
    operations = list(ContentStream(contents.get_object(), pdf).operations)
    hidden = _hidden_operations(page, operations)

    def text(leave_out: set[int]) -> str:
        stream = ContentStream(None, pdf)
        stream.operations = [o for i, o in enumerate(operations) if i not in leave_out]
        page[NameObject("/Contents")] = stream
        return page.extract_text()

    shown = {i for i, (_, op) in enumerate(operations) if op in SHOW and i not in hidden}
    return text(hidden), text(shown).strip() if hidden else ""


def read_resume(path: str | Path) -> Document:
    path = Path(path)
    if path.suffix.lower() == ".pdf":
        pdf = PdfReader(path)
        details = {str(k).lstrip("/"): str(v) for k, v in (pdf.metadata or {}).items()}
        full = "\n".join(p.extract_text() for p in pdf.pages)
        parts = [_split_pdf_page(pdf, p) for p in pdf.pages]
        return Document(full, "\n".join(v for v, _ in parts), "\n".join(h for _, h in parts if h), details)
    if path.suffix.lower() in {".txt", ".md"}:
        text = path.read_text(encoding="utf-8")
        return Document(text, text)
    raise ValueError(f"unsupported resume type: {path.suffix}")


def read_page(path: str | Path | None) -> Document:
    """A saved portfolio page. Comments in a web page are never shown to a visitor, so they count as hidden."""
    if not path:
        return Document("(no portfolio)", "(no portfolio)")
    text = Path(path).read_text(encoding="utf-8")
    comments = re.findall(r"<!--(.*?)(?:-->|\Z)", text, re.DOTALL)
    return Document(text, re.sub(r"<!--.*?(?:-->|\Z)", "", text, flags=re.DOTALL), "\n".join(comments).strip())
